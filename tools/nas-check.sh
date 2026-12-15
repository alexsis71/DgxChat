#!/usr/bin/env bash
# Проверка цепочки «приложение → Caddy на NAS → VPN → песочница и модель на DGX» после обновления DSM, перезагрузки NAS
# или правки Caddyfile. Запускается с ПК (Git Bash / WSL), нужны SSH-алиасы nas-sl и dgx-sl; секреты не печатает.
#
#   .	ools
as-check.cmd            # из PowerShell или cmd (вызывает Git Bash; простой bash в PowerShell — это WSL)
#   bash tools/nas-check.sh          # из Git Bash
#   NAS=nas-sl DGX=dgx-sl HOST=ds888.dscloud.me PORT=8002 bash tools/nas-check.sh   # значения по умолчанию
#
# Код возврата: 0 — ошибок нет (предупреждения возможны), 1 — есть ошибки.
set -u

NAS=${NAS:-nas-sl}
DGX=${DGX:-dgx-sl}
HOST=${HOST:-ds888.dscloud.me}
PORT=${PORT:-8002}
SSH="ssh -o BatchMode=yes -o ConnectTimeout=10"

fails=0
warns=0
ok()   { printf '  [ OK ] %s\n' "$*"; }
bad()  { printf '  [FAIL] %s\n' "$*"; fails=$((fails + 1)); }
warn() { printf '  [WARN] %s\n' "$*"; warns=$((warns + 1)); }
sec()  { printf '\n== %s\n' "$*"; }
# значение ключа из вывода удалённого скрипта (строки вида key=value)
val()  { printf '%s\n' "$1" | awk -F= -v k="$2" '$1 == k {sub(/^[^=]*=/, ""); print; exit}'; }

# ---------------------------------------------------------------------------------------------------------------- NAS
sec "NAS ($NAS)"
nas_out=$($SSH "$NAS" 'sh -s' 2>&1 <<'REMOTE'
ver=$(grep '^productversion' /etc.defaults/VERSION | cut -d'"' -f2)
build=$(grep '^buildnumber' /etc.defaults/VERSION | cut -d'"' -f2)
fix=$(grep '^smallfixnumber' /etc.defaults/VERSION | cut -d'"' -f2)
echo "dsm=$ver-$build Update $fix"
echo "boot=$(uptime -s 2>/dev/null)"
echo "sshport=$(grep '^ssh_port' /etc/synoinfo.conf | cut -d'"' -f2)"
cfg=$(curl -s -m 5 http://localhost:2019/config/ 2>/dev/null)
if [ -n "$cfg" ]; then echo "caddy_admin=yes"; else echo "caddy_admin=no"; fi
for r in /run /fetch /image /screenshot /files/ /shared/ /pdf/extract /pdf/create /dgx/status /services/images; do
  case "$cfg" in *"$r"*) echo "route$r=yes" ;; *) echo "route$r=NO" ;; esac
done
echo "caddyfile=$(ls -l --time-style=+%Y-%m-%d_%H:%M /volume1/@appdata/caddy/Caddyfile 2>/dev/null | awk '{print $6}')"
echo "run_timeout=$(awk '/handle @sbx_run/ {f=1} f && /response_header_timeout/ {print $2; exit}' /volume1/@appdata/caddy/Caddyfile 2>/dev/null)"
echo "caddy_backups=$(ls /volume1/@appdata/caddy/Caddyfile.bak-* 2>/dev/null | wc -l)"
echo "secrets_dir=$([ -d /volume1/@appdata/caddy/secrets ] && echo yes || echo no)"
echo "caddy_errors=$(tail -n 300 /volume1/@appdata/caddy/caddy.log 2>/dev/null | grep -c '"level":"error"')"
echo "vpn_udp=$(netstat -lun 2>/dev/null | grep -c ':1194')"
echo "vpn_server_line=$(grep -c '^server 10.8.0.0' /usr/syno/etc/packages/VPNCenter/openvpn/openvpn.conf 2>/dev/null)"
echo "vpn_mssfix=$(grep '^mssfix' /usr/syno/etc/packages/VPNCenter/openvpn/openvpn.conf 2>/dev/null | cut -d' ' -f2)"
echo "vpn_clientip=$([ -e /usr/syno/etc/packages/VPNCenter/openvpn/client-ip ] && echo yes || echo no)"
echo "cert_task=$(grep -l 'sync-dsm-cert' /usr/syno/etc/synoschedule.d/root/*.task 2>/dev/null | wc -l)"
echo "disk=$(df -P /volume1 | awk 'NR==2 {print $5}')"
echo "extip=$(for u in https://api.ipify.org https://checkip.amazonaws.com https://ifconfig.me; do ip=$(curl -s -m 6 $u | tr -d '[:space:]'); if [ -n "$ip" ]; then echo $ip; break; fi; done)"
echo "dgx_sandbox=$(curl -s -o /dev/null -w '%{http_code}' -m 6 http://10.8.0.10:8020/health)"
echo "dgx_vllm=$(curl -s -o /dev/null -w '%{http_code}' -m 6 http://10.8.0.10:8002/v1/models)"
REMOTE
) && nas_ok=1 || nas_ok=0

if [ "$nas_ok" = 0 ] || [ -z "$(val "$nas_out" dsm)" ]; then
  bad "SSH до $NAS недоступен или скрипт не отработал (порт 4222 сохранился? ключ на месте?): $(printf '%s' "$nas_out" | head -2)"
else
  ok "DSM $(val "$nas_out" dsm), загружен $(val "$nas_out" boot)"
  [ "$(val "$nas_out" sshport)" = "4222" ] && ok "порт SSH 4222" || bad "порт SSH в /etc/synoinfo.conf: '$(val "$nas_out" sshport)' (ожидался 4222)"
  [ "$(val "$nas_out" caddy_admin)" = yes ] && ok "Caddy работает (админ-API отвечает)" \
    || bad "Caddy не отвечает на localhost:2019: запустите его в Центре пакетов (после обновления DSM пакет мог остановиться)"
  missing=""
  for r in /run /fetch /image /screenshot /files/ /shared/ /pdf/extract /pdf/create /dgx/status /services/images; do
    [ "$(val "$nas_out" "route$r")" = yes ] || missing="$missing $r"
  done
  [ -z "$missing" ] && ok "в конфигурации Caddy есть все маршруты песочницы" \
    || bad "в работающей конфигурации Caddy нет маршрутов:$missing (Caddyfile не подхвачен? sh ~/caddy-bundle/caddy-update-files-route.sh)"
  ok "Caddyfile изменён $(val "$nas_out" caddyfile); бэкапов: $(val "$nas_out" caddy_backups)"
  rt=$(val "$nas_out" run_timeout)
  rt=${rt%s}
  case "$rt" in
    ''|*[!0-9]*) warn "не удалось прочитать ожидание ответа /run в Caddyfile" ;;
    *) [ "$rt" -ge 75 ] && ok "Caddy ждёт ответ /run до ${rt} с (запуск по просьбе модели идёт до 60 с)" \
         || warn "Caddy ждёт ответ /run только ${rt} с: запуски дольше этого оборвутся ошибкой 502/504 (sudo sh ~/caddy-bundle/caddy-update-files-route.sh на NAS)" ;;
  esac
  [ "$(val "$nas_out" secrets_dir)" = yes ] && ok "каталог секретов Caddy на месте" || bad "нет каталога секретов /volume1/@appdata/caddy/secrets"
  errs=$(val "$nas_out" caddy_errors)
  [ "${errs:-0}" = 0 ] && ok "в логе Caddy нет ошибок (последние 300 строк)" || warn "в логе Caddy ошибок: $errs (tail /volume1/@appdata/caddy/caddy.log)"
  [ "$(val "$nas_out" vpn_udp)" -ge 1 ] 2>/dev/null && ok "OpenVPN слушает UDP 1194" || bad "OpenVPN не слушает UDP 1194 (VPN Server остановлен?)"
  [ "$(val "$nas_out" vpn_server_line)" = 1 ] && ok "настройки VPN Server на месте (сеть 10.8.0.0, mssfix $(val "$nas_out" vpn_mssfix))" \
    || bad "в openvpn.conf нет 'server 10.8.0.0': настройки VPN сброшены?"
  [ "$(val "$nas_out" vpn_clientip)" = yes ] && ok "фиксированные адреса VPN-клиентов (client-ip) на месте" || warn "нет файла client-ip: у DGX мог смениться адрес 10.8.0.10"
  [ "$(val "$nas_out" cert_task)" -ge 1 ] 2>/dev/null && ok "задача синхронизации сертификата DSM → Caddy есть в планировщике" \
    || warn "в планировщике нет задачи sync-dsm-cert.sh (сертификат Caddy перестанет обновляться)"
  disk=$(val "$nas_out" disk)
  case "${disk%\%}" in ''|*[!0-9]*) warn "занятость тома не определена" ;; *) [ "${disk%\%}" -lt 90 ] && ok "том /volume1 занят на $disk" || warn "том /volume1 занят на $disk" ;; esac
  [ "$(val "$nas_out" dgx_sandbox)" = 401 ] && ok "NAS → DGX по VPN: песочница отвечает (401 без токена, это норма)" \
    || bad "NAS не достаёт песочницу DGX по VPN (10.8.0.10:8020): http '$(val "$nas_out" dgx_sandbox)' (клиент VPN на DGX не подключён?)"
  [ "$(val "$nas_out" dgx_vllm)" = 200 ] && ok "NAS → DGX по VPN: модель отвечает (200)" \
    || bad "NAS не достаёт модель DGX (10.8.0.10:8002): http '$(val "$nas_out" dgx_vllm)'"
fi

# ---------------------------------------------------------------------------------------------------------------- DGX
sec "DGX ($DGX)"
dgx_out=$($SSH "$DGX" 'sh -s' 2>&1 <<'REMOTE'
echo "sandbox_unit=$(systemctl --user is-active dgx-sandbox.service 2>/dev/null)"
echo "image=$(docker images dgx-sandbox --format '{{.Size}}' 2>/dev/null | head -1)"
echo "model_switch=$(curl -s -m 6 http://127.0.0.1:8033/v1/model-switch | python3 -c 'import json,sys; s=json.load(sys.stdin); print(s["status"], s["active_model"] or "-")' 2>/dev/null)"
echo "disk=$(df -P / | awk 'NR==2 {print $5}')"
python3 - <<'PY'
import json, os, urllib.request

try:
    token = open(os.path.expanduser('~/.config/dgx-sandbox/token')).read().strip()
except OSError:
    token = ''


def run(body):
    req = urllib.request.Request("http://10.8.0.10:8020/run", data=json.dumps(body).encode(), method="POST")
    req.add_header("Authorization", "Bearer " + token)
    return json.loads(urllib.request.urlopen(req, timeout=60).read())


try:
    health = json.loads(urllib.request.urlopen(urllib.request.Request(
        "http://10.8.0.10:8020/health", headers={"Authorization": "Bearer " + token}), timeout=10).read())
    print("repos=%s" % ("yes" if health.get("repos") else "no"))
    print("shared=%s" % ("yes" if health.get("shared_chats") else "no"))
except Exception:  # noqa: BLE001
    print("repos=unknown")
for name, body, want in (("py", {"code": "print(6*7)"}, "42"), ("bash", {"code": "echo ok", "shell": True}, "ok")):
    try:
        r = run(body)
        print("run_%s=%s" % (name, "ok" if r.get("stdout", "").strip() == want else "bad:" + str(r.get("status"))))
    except Exception as error:  # noqa: BLE001
        print("run_%s=error:%s" % (name, type(error).__name__))
PY
REMOTE
) && dgx_ok=1 || dgx_ok=0

if [ "$dgx_ok" = 0 ] || [ -z "$(val "$dgx_out" sandbox_unit)" ]; then
  bad "SSH до $DGX недоступен или скрипт не отработал (алиас идёт на 10.8.0.10: ПК должен быть подключён к OpenVPN): $(printf '%s' "$dgx_out" | head -2)"
else
  [ "$(val "$dgx_out" sandbox_unit)" = active ] && ok "служба dgx-sandbox активна" || bad "служба dgx-sandbox: '$(val "$dgx_out" sandbox_unit)'"
  [ -n "$(val "$dgx_out" image)" ] && ok "образ dgx-sandbox на месте ($(val "$dgx_out" image))" || bad "нет образа dgx-sandbox"
  case "$(val "$dgx_out" model_switch)" in
    ready\ *) ok "модель DGX готова: $(val "$dgx_out" model_switch)" ;;
    '') bad "не удалось прочитать /v1/model-switch на DGX (127.0.0.1:8033)" ;;
    *) warn "model-switch: $(val "$dgx_out" model_switch)" ;;
  esac
  [ "$(val "$dgx_out" shared)" = yes ] && ok "общие чаты на DGX включены (хранилище вкладки «Общие»)" \
    || bad "сервер песочницы без общих чатов (shared_chats): обновите sandbox_server.py и shared_chats.py на DGX"
  case "$(val "$dgx_out" repos)" in
    yes) ok "репозитории пользователя подключены к песочнице (/repos, только чтение)" ;;
    no) ok "репозитории к песочнице не подключены (необязательно: tools/sandbox/systemd/dgx-sandbox-repos.conf)" ;;
    *) warn "не удалось узнать, подключены ли репозитории (/health песочницы)" ;;
  esac
  [ "$(val "$dgx_out" run_py)" = ok ] && ok "песочница выполняет Python" || bad "песочница не выполнила Python: $(val "$dgx_out" run_py)"
  [ "$(val "$dgx_out" run_bash)" = ok ] && ok "песочница выполняет bash" || bad "песочница не выполнила bash: $(val "$dgx_out" run_bash)"
  d=$(val "$dgx_out" disk)
  case "${d%\%}" in ''|*[!0-9]*) ;; *) [ "${d%\%}" -lt 90 ] && ok "диск DGX занят на $d" || warn "диск DGX занят на $d" ;; esac
fi

# --------------------------------------------------------------------------------------------- снаружи (с этого ПК)
sec "Снаружи: https://$HOST:$PORT"
for r in run fetch image screenshot shared/chats pdf/extract pdf/create dgx/status services/images/status; do
  code=$(curl -s -o /dev/null -w '%{http_code}' -m 15 -X POST "https://$HOST:$PORT/llm/sandbox/$r" -d '{}' 2>/dev/null)
  [ "$code" = 401 ] && ok "POST /llm/sandbox/$r → 401 (адрес доступен, ключ нужен)" \
    || bad "POST /llm/sandbox/$r → '$code' (ожидалось 401: проброс портов, DDNS или Caddy)"
done
enddate=$(echo | openssl s_client -connect "$HOST:$PORT" -servername "$HOST" 2>/dev/null | openssl x509 -noout -enddate 2>/dev/null | cut -d= -f2)
if [ -n "$enddate" ]; then
  left=$(( ( $(date -d "$enddate" +%s 2>/dev/null || echo 0) - $(date +%s) ) / 86400 ))
  if [ "$left" -gt 14 ]; then ok "сертификат действует ещё $left дн. (до $enddate)"
  elif [ "$left" -gt 0 ]; then warn "сертификат истекает через $left дн. (до $enddate): проверьте sync-dsm-cert.sh"
  else bad "сертификат истёк или срок не разобран: $enddate"; fi
else
  bad "не удалось получить сертификат $HOST:$PORT"
fi
dns_ip=$(nslookup "$HOST" 2>/dev/null | awk '/^Address/ {a=$NF} END {print a}')
nas_ip=$(val "${nas_out:-}" extip)
if [ -n "$dns_ip" ] && [ -n "$nas_ip" ]; then
  [ "$dns_ip" = "$nas_ip" ] && ok "DDNS $HOST → $dns_ip совпадает с внешним адресом NAS" \
    || bad "DDNS $HOST → $dns_ip, а внешний адрес NAS $nas_ip: обновите DDNS (Панель управления → Внешний доступ → DDNS)"
else
  warn "адрес DDNS ($dns_ip) и внешний адрес NAS ($nas_ip) не удалось сравнить"
fi

printf '\nИтого: ошибок %d, предупреждений %d\n' "$fails" "$warns"
[ "$fails" = 0 ]
