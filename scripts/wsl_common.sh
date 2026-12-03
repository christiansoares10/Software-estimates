# Shared helpers for Windows (WSL / Ubuntu) scripts.
ZIP_URL="https://codeload.github.com/christiansoares10/Software-estimates/zip/refs/heads/claude/construction-estimating-app-7woj8t"
ZIP_DIR="Software-estimates-claude-construction-estimating-app-7woj8t"

win_home() {  # the Windows user folder, e.g. /mnt/c/Users/Christian
  local p
  p="$(powershell.exe -NoProfile -Command '$env:USERPROFILE' 2>/dev/null | tr -d '\r')"
  [ -n "$p" ] && wslpath "$p" 2>/dev/null
}

start_db() {
  if ! pg_isready -q 2>/dev/null; then
    echo "(iniciando o banco de dados - pode pedir a senha do Ubuntu)"
    sudo service postgresql start >/dev/null
    for i in $(seq 1 20); do pg_isready -q && break; sleep 1; done
  fi
}

fetch_zip() {  # download the latest version; fall back to a zip in the Windows Downloads folder
  local out="$1" wh
  if curl -fsSL -o "$out" "$ZIP_URL"; then return 0; fi
  wh="$(win_home)"
  for z in "$wh/Downloads/$ZIP_DIR.zip" "$wh/Downloads/$ZIP_DIR (1).zip"; do
    [ -f "$z" ] && cp "$z" "$out" && return 0
  done
  echo "Nao consegui baixar o app. Baixe o .zip pelo navegador (link do passo a passo) e rode de novo."
  return 1
}
