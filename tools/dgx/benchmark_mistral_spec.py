"""Isolated EAGLE/CUDA Graph experiments. Always restore the original Mistral container."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import statistics
import subprocess
import time
import urllib.error
import urllib.request

BASE = 'http://127.0.0.1:8002'
ROOT = Path.home() / 'model-switch/spec-benchmark-20261107'
ORIGINAL = 'mistral-small4-nvfp4'
DRAFT_REPO = 'mistralai/Mistral-Small-4-119B-2603-eagle'
DRAFT_REV = '9a8ea22dca0161ff7af7879f4a0000f65314797d'
DRAFT = Path.home() / 'models/Mistral-Small-4-119B-2603-eagle'
NAMES = ['mistral-small4-exp-eagle', 'mistral-small4-exp-graphs', 'mistral-small4-exp-eagle-graphs']
PROMPTS = [
    'Напиши подробную статью на русском языке о том, как устроены транзакции баз данных. Объясни ACID, уровни изоляции, блокировки и журналирование с примерами. Не менее 900 слов.',
    'Write a complete Python implementation of a thread-safe LRU cache with TTL expiration, metrics, type hints and detailed unit tests. Explain the edge cases after the code.',
    'Дай подробный план разработки приложения для анализа табличных данных: импорт CSV и Excel, проверка качества, расчёты, графики, экспорт отчётов и тестирование. Не менее 900 слов.',
]


def run(*args, timeout=45):
    return subprocess.check_output(list(args), text=True, stderr=subprocess.STDOUT, timeout=timeout).strip()


def inspect(name):
    return json.loads(run('docker', 'inspect', name))[0]


def save(name, value):
    temp = ROOT / (name + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2))
    os.replace(temp, ROOT / name)


def state(phase, **extra):
    save('state.json', {'phase': phase, 'updated': time.time(), **extra})
    print(json.dumps({'phase': phase, **extra}, ensure_ascii=False), flush=True)


def api(path, body=None, timeout=30, base=BASE, token=None):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


def memory():
    values = dict(line.split(':', 1) for line in Path('/proc/meminfo').read_text().splitlines())
    return {k: int(values[k].split()[0]) * 1024 for k in ('MemTotal', 'MemAvailable', 'SwapTotal', 'SwapFree')}


def download():
    state('download_eagle')
    code = ("from huggingface_hub import snapshot_download; "
            "snapshot_download(%r, revision=%r, local_dir=%r, max_workers=2)" % (DRAFT_REPO, DRAFT_REV, str(DRAFT)))
    env = dict(os.environ, HF_HUB_DISABLE_XET='1', HF_HUB_DOWNLOAD_TIMEOUT='120')
    subprocess.run([str(Path.home()/'jupyterlab/.venv/bin/python'), '-c', code], env=env, check=True, timeout=600)
    with urllib.request.urlopen('https://huggingface.co/api/models/' + DRAFT_REPO + '/revision/' + DRAFT_REV + '?blobs=true', timeout=30) as response:
        metadata = json.load(response)
    for entry in metadata['siblings']:
        path = DRAFT / entry['rfilename']
        assert path.stat().st_size == entry['size'], path
        if entry.get('lfs', {}).get('sha256'):
            with path.open('rb') as stream:
                assert hashlib.file_digest(stream, 'sha256').hexdigest() == entry['lfs']['sha256'], path
    save('draft-manifest.json', metadata)


def stop_images():
    if not inspect('qwen-image-sd')['State']['Running']:
        return
    token = (Path.home()/'.config/dgx-sandbox/token').read_text().strip()
    try:
        result = api('/services/images/stop', {}, timeout=40, base='http://10.8.0.10:8020', token=token)
        assert result['status'] == 'stopped', result
    except urllib.error.HTTPError as error:
        if error.code != 409:
            raise
        # The existing service can retain old job IDs across an sd-server restart.
        # User explicitly authorized stopping the server; only bypass an orphaned record, never a known active job.
        status = api('/services/images', base='http://10.8.0.10:8020', token=token)
        assert not status['active_requests'] and not status['uncertain_job'], status
        path = Path.home()/'.local/share/dgx-sandbox/shared/image-service.json'
        data = path.read_bytes()
        (ROOT/'image-state-before-stop.json').write_bytes(data)
        jobs = json.loads(data)['jobs']
        assert jobs, 'Busy status without known jobs'
        for job in jobs:
            try:
                api('/sdcpp/v1/jobs/' + job, base='http://127.0.0.1:8010')
                raise RuntimeError('Image job still exists; wait for completion')
            except urllib.error.HTTPError as missing:
                assert missing.code == 404, missing.code
        run('docker', 'stop', '--time', '30', 'qwen-image-sd', timeout=45)
        save('image-stop.json', {'orphaned_job_ids': jobs, 'action': 'explicit_user_authorized_docker_stop'})
    assert not inspect('qwen-image-sd')['State']['Running']


def ensure_idle(expect_api=True):
    token=(Path.home()/'.config/dgx-sandbox/token').read_text().strip()
    host='http://10.8.0.10:8020'
    for chat in api('/shared/chats',base=host,token=token)['chats']:
        if api('/shared/chats/%d/job'%chat['id'],base=host,token=token).get('job_id'):
            raise RuntimeError('An active web job must finish before switching')
    if expect_api:
        with urllib.request.urlopen(BASE+'/metrics',timeout=10) as response:
            data=response.read().decode()
        for line in data.splitlines():
            if line.startswith(('vllm:num_requests_running{','vllm:num_requests_waiting{')) and float(line.rsplit(' ',1)[1])>0:
                raise RuntimeError('An active inference request must finish before switching')


def create_profile(base, name, eagle, graphs):
    args = list(base['Config']['Cmd'])
    assert args[args.index('--max-model-len')+1] == '262144'
    if graphs:
        args.remove('--enforce-eager')
        args += ['--compilation-config', json.dumps({'mode': 0, 'cudagraph_mode': 'FULL_DECODE_ONLY',
                                                     'cudagraph_capture_sizes': [1,2,4,8]})]
    if eagle:
        args += ['--speculative-config', json.dumps({'method':'eagle', 'model':'/draft',
                                                     'num_speculative_tokens':3, 'max_model_len':262144})]
    cmd = ['docker','create','--name',name,'--restart','no','--gpus','all','--ipc','host','--network','host',
           '--shm-size','16g','--ulimit','memlock=-1','--ulimit','stack=67108864']
    for option in base['HostConfig']['SecurityOpt'] or []:
        cmd += ['--security-opt', option]
    for env in base['Config']['Env']:
        cmd += ['-e', env]
    for mount in base['Mounts']:
        cmd += ['-v', mount['Source']+':'+mount['Destination']+('' if mount['RW'] else ':ro')]
    if eagle:
        cmd += ['-v', str(DRAFT)+':/draft:ro']
    cmd += ['--entrypoint','vllm',base['Image'],*args]
    existing = subprocess.run(['docker','inspect',name],capture_output=True,text=True)
    if existing.returncode == 0:
        raise RuntimeError('Experiment container already exists: '+name)
    run(*cmd)
    save(name+'-args.json', args)


def wait_ready(name, timeout=1200):
    deadline = time.monotonic()+timeout
    while time.monotonic()<deadline:
        info = inspect(name)
        if not info['State']['Running']:
            raise RuntimeError('Container stopped: '+str(info['State']))
        try:
            models = api('/v1/models', timeout=3)
            assert models['data'][0]['max_model_len'] == 262144, models
            return
        except (OSError, ValueError, AssertionError):
            pass
        time.sleep(3)
    raise TimeoutError('Readiness timed out for '+name)


def stream(prompt, max_tokens, seed=42, reasoning='none'):
    body = {'model':'mistral-small-4','messages':[{'role':'user','content':prompt}], 'reasoning_effort':reasoning,
            'temperature':0.2,'seed':seed,'max_tokens':max_tokens, 'stream':True,'stream_options':{'include_usage':True}}
    req = urllib.request.Request(BASE+'/v1/chat/completions',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
    start=time.monotonic()
    first=None
    last=None
    usage={}
    finish=None
    text=''
    with urllib.request.urlopen(req,timeout=180) as response:
        for raw in response:
            if not raw.startswith(b'data: ') or raw.strip()==b'data: [DONE]':
                continue
            data=json.loads(raw[6:])
            if data.get('error'):
                raise RuntimeError(data['error'])
            if data.get('usage'):
                usage=data['usage']
            for choice in data.get('choices',[]):
                delta=choice.get('delta') or {}
                chunk=delta.get('content') or delta.get('reasoning') or delta.get('reasoning_content') or ''
                if chunk:
                    now=time.monotonic()
                    first=first or now
                    last=now
                    text+=chunk
                finish=choice.get('finish_reason') or finish
    elapsed=time.monotonic()-start
    tokens=usage.get('completion_tokens',0)
    assert tokens>1 and first and last and last>first and finish, (usage,text[:100],finish)
    assert text.strip() and max(text.count(ch) for ch in set(text))/len(text)<0.5, 'Degenerate output'
    return {'completion_tokens':tokens,'prompt_tokens':usage.get('prompt_tokens'), 'ttft_s':first-start,
            'total_s':elapsed,'decode_tps':(tokens-1)/(last-first),'overall_tps':tokens/elapsed,
            'finish':finish,'text':text}


def metrics():
    with urllib.request.urlopen(BASE+'/metrics',timeout=10) as response:
        data=response.read().decode()
    return '\n'.join(line for line in data.splitlines() if any(w in line for w in ('spec_decode','draft','acceptance')))


def benchmark(label):
    state('warmup',profile=label)
    stream('Explain database transactions in detail.',64)
    before=metrics()
    results=[]
    for repetition in range(2):
        for index,prompt in enumerate(PROMPTS):
            state('benchmark',profile=label,repetition=repetition,prompt=index)
            result=stream(prompt,384,seed=42+repetition)
            result.update(repetition=repetition,prompt=index)
            results.append(result)
            save(label+'-results.json',results)
    summary={'median_decode_tps':statistics.median(x['decode_tps'] for x in results),
             'median_ttft_s':statistics.median(x['ttft_s'] for x in results),
             'median_overall_tps':statistics.median(x['overall_tps'] for x in results),
             'memory':memory(),'requests':len(results)}
    (ROOT/(label+'-metrics-before.txt')).write_text(before)
    (ROOT/(label+'-metrics-after.txt')).write_text(metrics())
    save(label+'-summary.json',summary)
    return summary


def verify_tools():
    tool={'type':'function','function':{'name':'run_python','description':'Run Python', 'parameters':{
        'type':'object','properties':{'code':{'type':'string'},'network':{'type':'boolean'}},'required':['code']}}}
    messages=[{'role':'user','content':'Вызови run_python с кодом print(42), получи результат и кратко ответь.'}]
    kwargs={'model':'mistral-small-4','tools':[tool],'reasoning_effort':'high','temperature':0,'max_tokens':700}
    first=api('/v1/chat/completions',dict(kwargs,messages=messages),timeout=120)['choices'][0]['message']
    calls=first.get('tool_calls') or []
    assert len(calls)==1 and calls[0]['function']['name']=='run_python',first
    args=json.loads(calls[0]['function']['arguments'])
    assert args['code'].strip()=='print(42)',args
    token=(Path.home()/'.config/dgx-sandbox/token').read_text().strip()
    result=api('/run',{'code':'print(42)'},base='http://10.8.0.10:8020',token=token)
    assert result['stdout'].strip()=='42',result
    assistant={'role':'assistant','content':first.get('content'),'tool_calls':calls}
    reasoning=first.get('reasoning') or first.get('reasoning_content')
    if reasoning:
        assistant['reasoning_content']=reasoning
    messages += [assistant,{'role':'tool','tool_call_id':calls[0]['id'],'content':'stdout: 42; exit code: 0'}]
    final=api('/v1/chat/completions',dict(kwargs,messages=messages),timeout=120)['choices'][0]['message']
    assert not final.get('tool_calls') and '42' in (final.get('content') or ''),final
    return {'single_tool_call':True,'reasoning_round_trip':bool(reasoning),'answer':final['content']}


def rollback():
    for name in NAMES:
        result=subprocess.run(['docker','inspect',name],capture_output=True,text=True)
        if result.returncode==0 and json.loads(result.stdout)[0]['State']['Running']:
            run('docker','stop','--time','30',name,timeout=45)
    if not inspect(ORIGINAL)['State']['Running']:
        run('docker','start',ORIGINAL)


def main():
    ROOT.mkdir(parents=True,exist_ok=True)
    parser=argparse.ArgumentParser()
    parser.add_argument('--rollback',action='store_true')
    args=parser.parse_args()
    if args.rollback:
        rollback()
        return
    signal.signal(signal.SIGTERM,lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    with (Path.home()/'model-switch/switch.lock').open('w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        base=inspect(ORIGINAL)
        assert base['State']['Running'] and not inspect('qwen38-fp4local')['State']['Running']
        save('baseline-inspect.json',base)
        (ROOT/'baseline-inspect.json').chmod(0o600)
        profiles=Path.home()/'model-switch/profiles.json'
        (ROOT/'profiles-before.json').write_bytes(profiles.read_bytes())
        outcomes={}
        try:
            download()
            ensure_idle()
            state('stop_image_server')
            stop_images()
            outcomes['baseline_eager']=benchmark('baseline_eager')
            outcomes['baseline_eager']['tool_check']=verify_tools()
            save('summary.json',outcomes)
            current=ORIGINAL
            for label,name,eagle,graphs in [('eagle_eager',NAMES[0],True,False),('graphs',NAMES[1],False,True),('eagle_graphs',NAMES[2],True,True)]:
                ensure_idle(expect_api=current is not None)
                assert not inspect('qwen-image-sd')['State']['Running'], 'Image server restarted during experiment'
                create_profile(base,name,eagle,graphs)
                state('starting',profile=label,container=name)
                if current is not None and inspect(current)['State']['Running']:
                    run('docker','stop','--time','60',current,timeout=75)
                current=None
                start=time.monotonic()
                try:
                    run('docker','start',name)
                    wait_ready(name)
                    ready_s=time.monotonic()-start
                    result=benchmark(label)
                    result['startup_s']=ready_s
                    result['tool_check']=verify_tools()
                    outcomes[label]=result
                    current=name
                except Exception as error:
                    outcomes[label]={'error':str(error)}
                finally:
                    (ROOT/(label+'-container.log')).write_text(run('docker','logs',name,timeout=30))
                    if current is None and inspect(name)['State']['Running']:
                        run('docker','stop','--time','30',name,timeout=45)
                save('summary.json',outcomes)
            state('complete',summary=outcomes)
        finally:
            state('restoring_baseline',summary=outcomes)
            rollback()
            wait_ready(ORIGINAL)
            assert profiles.read_bytes()==(ROOT/'profiles-before.json').read_bytes()
            state('finished',summary=outcomes,baseline_restored=True)


if __name__=='__main__':
    main()
