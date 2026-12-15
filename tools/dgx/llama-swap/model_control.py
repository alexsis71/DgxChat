"""Explicit selection of the registered DGX text containers through llama-swap."""
from contextlib import contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys
import threading
from urllib.request import Request, urlopen


@dataclass(frozen=True)
class Profile:
    model: str
    title: str
    container: str
    port: int = 18038
    min_memory: int = 0
    exclusive_image: bool = False

    @property
    def url(self):
        return f'http://127.0.0.1:{self.port}'


PROFILES = {
    'qwen': Profile('qwen3.8-flash-next', 'Qwen 3.8 Flash Next', 'qwen38-fp4local-sglang-parallel', min_memory=86),
    'qwen4': Profile('qwen4-35b-a3b-nvfp4', 'Qwen4 35B A3B NVFP4', 'qwen4-cfky-candidate', port=18042, min_memory=76),
    'hy4': Profile('hy4-flash', 'Hy4 Flash', 'hy4-flash', port=18044, exclusive_image=True),
    'mistral': Profile('mistral-small-4', 'Mistral Small 4', 'mistral-small4-llama-swap',
                       port=18003, min_memory=82, exclusive_image=True),
    'inkling': Profile('inkling-2-mini-uncensored-nvfp4', 'Inkling 2 Mini Uncensored NVFP4',
                       'inkling2-mini-uncensored-nvfp4', port=18046, min_memory=76),
}
BY_MODEL = {profile.model: profile for profile in PROFILES.values()}
ALIASES = {'qwen4-35b-a3b-nvfp': PROFILES['qwen4'].model}
CONTROL_PATH = '/v1/model-switch'
IMAGE_CONTAINER = 'qwen-image-sd'


class SwitchError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def docker(*args):
    return subprocess.check_output(['docker', *args], text=True, timeout=100, stderr=subprocess.STDOUT).strip()


def fetch(base, path, *, post=False, timeout=3):
    with urlopen(Request(base + path, method='POST' if post else 'GET'), timeout=timeout) as response:
        return response.read(4 * 1024**2)


def running_containers():
    return set(docker('ps', '--format', '{{.Names}}').splitlines())


def model_ids(data):
    return {entry['id'] for entry in json.loads(data)['data']}


def idle(profile):
    metrics = fetch(profile.url, '/metrics').decode().splitlines()
    samples = [float(line.split()[1]) for line in metrics if line.startswith((
        'vllm:num_requests_running{', 'vllm:num_requests_waiting{',
        'sglang:num_running_reqs{', 'sglang:num_queue_reqs{', 'sglang:num_grammar_queue_reqs{',
        'llamacpp:requests_processing ', 'llamacpp:requests_deferred ',
    ))]
    return bool(samples) and not any(samples)


class ModelControl:
    def __init__(self, swap, log=print):
        self.swap = swap
        self.log = log
        self.lock = threading.Lock()
        self.inflight = 0
        self.target = None
        self.phase = ''
        self.failure = ''
        self.warning = ''

    def snapshot(self):
        with self.lock:
            return self._snapshot()

    def _active(self):
        names = running_containers()
        candidates = [profile for profile in BY_MODEL.values() if profile.container in names]
        if len(candidates) > 1:
            raise SwitchError(409, 'Запущено несколько зарегистрированных контейнеров моделей.')
        return next(iter(candidates), None)

    def _ready(self, profile):
        try:
            return profile is not None and profile.model in model_ids(fetch(profile.url, '/v1/models'))
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def _snapshot(self):
        active = None
        status = 'switching' if self.target else 'offline'
        error = self.failure or self.warning
        if not self.target:
            try:
                candidate = self._active()
                if self._ready(candidate):
                    active = candidate.model
                    status = 'ready'
                elif candidate:
                    status = 'loading'
            except (SwitchError, OSError, subprocess.SubprocessError) as exc:
                self.log(f'model-switch status: {exc}')
                status = 'unavailable'
                error = 'Не удалось определить текущую модель DGX.'
            if self.failure:
                status = 'failed'
        return {'status': status, 'active_model': active, 'target_model': self.target,
                'phase': self.phase, 'error': error,
                'models': [{'id': profile.model, 'name': profile.title} for profile in BY_MODEL.values()]}

    def select(self, model):
        if not isinstance(model, str) or model not in BY_MODEL:
            raise SwitchError(400, 'Неизвестная модель DGX.')
        with self.lock:
            if self.target:
                if self.target == model:
                    return 202, self._snapshot()
                raise SwitchError(409, 'На DGX уже идёт переключение модели.')
            active = self._active()
            if active == BY_MODEL[model] and self._ready(active):
                self.failure = ''
                return 200, self._snapshot()
            if self.inflight:
                raise SwitchError(409, 'Дождитесь завершения запросов к текущей модели.')
            if active:
                try:
                    can_stop = idle(active)
                except (OSError, ValueError, IndexError):
                    can_stop = False
                if not can_stop:
                    raise SwitchError(409, 'Текущая модель занята или ещё не готова. Повторите позже.')
            self.target, self.phase, self.failure = model, 'stopping', ''
            self.warning = ''
            threading.Thread(target=self._switch, args=(active, BY_MODEL[model]), daemon=True).start()
            return 202, self._snapshot()

    def _progress(self, phase):
        with self.lock:
            self.phase = phase

    def _stop(self, profile):
        fetch(self.swap, '/api/models/unload/' + profile.model, post=True, timeout=110)
        # A container started manually has no owner in llama-swap yet.
        if profile.container in running_containers():
            if self._ready(profile) and not idle(profile):
                raise RuntimeError('Model has active direct inference')
            docker('stop', '--time', '30', profile.container)

    def _load(self, profile):
        fetch(self.swap, '/api/models/resume', post=True, timeout=10)
        data = fetch(self.swap, '/upstream/' + profile.model + '/v1/models', timeout=1260)
        if profile.model not in model_ids(data) or not self._ready(profile):
            raise RuntimeError('Model API returned an unexpected model ID')

    def _lifecycle(self, action, profile):
        key = next(name for name, spec in PROFILES.items() if spec == profile)
        subprocess.run([sys.executable, str(Path(__file__).with_name('lifecycle.py')), action, key],
                       check=True, timeout=100)

    def _prepare(self, profile):
        try:
            self._lifecycle('prepare', profile)
        except (OSError, subprocess.SubprocessError) as error:
            raise SwitchError(409, 'Проверьте файлы модели и дождитесь завершения генерации изображений.') from error

    def _switch(self, previous, target):
        error = warning = ''
        load_attempted = False
        restore_images = False
        ready = previous
        try:
            # Verify registration and Docker configuration before stopping the current model.
            if target.model not in model_ids(fetch(self.swap, '/v1/models')):
                raise RuntimeError('Target is not registered in llama-swap')
            docker('container', 'inspect', '--format', '{{.Id}}', target.container)
            restore_images = IMAGE_CONTAINER in running_containers()
            self._prepare(target)
            if previous:
                self._stop(previous)
            self._progress('starting')
            load_attempted = True
            self._load(target)
            ready = target
        except Exception as exc:
            self.log(f'model-switch {target.model}: {exc}')
            error = 'Не удалось запустить ' + target.title + '.'
            if isinstance(exc, SwitchError):
                error += ' ' + str(exc)
            try:
                self._progress('rollback')
                if load_attempted:
                    self._stop(target)
                if previous and not self._ready(previous):
                    self._load(previous)
                if previous and self._ready(previous):
                    error += ' Активна ' + previous.title + '.'
            except Exception as rollback_error:
                self.log(f'model-switch rollback: {rollback_error}')
                error += ' Восстановление предыдущей модели не удалось.'
                ready = None
        finally:
            if restore_images and ready and not ready.exclusive_image:
                try:
                    self._lifecycle('restore-images', ready)
                except (OSError, subprocess.SubprocessError) as image_error:
                    self.log(f'model-switch image restore: {image_error}')
                    warning = 'Генератор изображений остался выключен.'
                    if error:
                        error += ' ' + warning
                    else:
                        warning = 'Активна ' + ready.title + '. ' + warning
            with self.lock:
                self.target, self.phase, self.failure, self.warning = None, '', error, warning

    @contextmanager
    def inference(self, model):
        with self.lock:
            if self.target:
                raise SwitchError(503, 'На DGX идёт переключение модели.')
            profile = self._active()
            if not self._ready(profile):
                raise SwitchError(503, 'Выберите готовую модель DGX в настройках.')
            if model != profile.model:
                raise SwitchError(409, 'Активная модель DGX: ' + profile.model + '. Обновите выбор модели.')
            self.inflight += 1
        try:
            yield profile.url
        finally:
            with self.lock:
                self.inflight -= 1
