#!/usr/bin/env bash
set -e

echo "=================================================="
echo "🎸 INSTALADOR UNIVERSAL - ORELHÃO ROCK JUKEBOX"
echo "=================================================="

# Repositório no GitHub (ajuste se mudar o nome)
REPO_URL="${REPO_URL:-https://github.com/samuelfar/Junkebox.git}"
PASTA_PROJETO="$HOME/orelhao"
USUARIO_ATUAL="$(whoami)"
USER_UID="$(id -u)"

# 1. Atualiza o sistema e instala dependências básicas (incluindo pactl/pulseaudio)
echo "[1/6] Atualizando o sistema e instalando dependências..."
if command -v apt-get &> /dev/null; then
    sudo apt-get update && sudo apt-get upgrade -y
    sudo apt-get install -y git python3 python3-venv python3-pip ffmpeg unclutter curl unzip pulseaudio-utils
elif command -v dnf &> /dev/null; then
    sudo dnf upgrade --refresh -y
    sudo dnf install -y git python3 python3-pip ffmpeg unclutter curl unzip pulseaudio-utils
elif command -v pacman &> /dev/null; then
    sudo pacman -Syu --noconfirm git python python-pip ffmpeg unclutter curl unzip libpulse
elif command -v zypper &> /dev/null; then
    sudo zypper --non-interactive refresh && sudo zypper --non-interactive update
    sudo zypper --non-interactive install git python3 python3-pip ffmpeg unclutter curl unzip pulseaudio-utils
else
    echo "⚠️ Gerenciador de pacotes não reconhecido automaticamente."
    echo "Certifique-se de atualizar o sistema e ter: git, python3, pip, venv, ffmpeg, unclutter, curl, unzip, pactl (pulseaudio-utils/libpulse), deno e chromium/chrome."
fi

# 1.1 Garante runtime JavaScript (Deno) para o yt-dlp baixar do YouTube sem erro 403
if ! command -v deno &> /dev/null && ! command -v node &> /dev/null; then
    echo "Instalando Deno (runtime JS para o yt-dlp)..."
    if command -v pacman &> /dev/null; then
        sudo pacman -S --noconfirm deno || true
    else
        curl -fsSL https://deno.land/install.sh | sh || true
        export PATH="$HOME/.deno/bin:$PATH"
    fi
fi

# 1.2 Verifica se já existe Chromium ou Google Chrome instalado
if ! command -v chromium &> /dev/null && ! command -v chromium-browser &> /dev/null && ! command -v google-chrome &> /dev/null; then
    echo "Nenhum navegador Chromium/Chrome encontrado. Instalando..."
    if command -v apt-get &> /dev/null; then
        sudo apt-get install -y chromium || sudo apt-get install -y chromium-browser || {
            echo "Baixando Google Chrome oficial (.deb)..."
            curl -fsSL https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb -o /tmp/chrome.deb
            sudo apt-get install -y /tmp/chrome.deb
            rm -f /tmp/chrome.deb
        }
    elif command -v dnf &> /dev/null; then
        sudo dnf install -y chromium || {
            echo "Baixando Google Chrome oficial (.rpm)..."
            sudo dnf install -y https://dl.google.com/linux/direct/google-chrome-stable_current_x86_64.rpm
        }
    elif command -v pacman &> /dev/null; then
        sudo pacman -S --noconfirm chromium
    elif command -v zypper &> /dev/null; then
        sudo zypper --non-interactive install chromium
    fi
fi

# 2. Clona ou atualiza o repositório
echo "[2/6] Obtendo código do GitHub em $PASTA_PROJETO..."
if [ -d "$PASTA_PROJETO/.git" ]; then
    echo "Repositório já existe. Atualizando com git pull..."
    git -C "$PASTA_PROJETO" pull
else
    if [ -d "$PASTA_PROJETO" ] && [ "$(ls -A "$PASTA_PROJETO")" ]; then
        echo "⚠️ A pasta $PASTA_PROJETO já existe e não é um repositório Git."
        echo "Mova ou faça backup dos seus arquivos antes de continuar."
        exit 1
    fi
    git clone "$REPO_URL" "$PASTA_PROJETO"
fi

mkdir -p "$PASTA_PROJETO/midias"

# 3. Cria ambiente virtual Python e instala Flask + yt-dlp atualizados
echo "[3/6] Configurando ambiente Python (venv), Flask e yt-dlp..."
python3 -m venv "$PASTA_PROJETO/venv"
"$PASTA_PROJETO/venv/bin/pip" install --upgrade pip
"$PASTA_PROJETO/venv/bin/pip" install --upgrade flask yt-dlp

# 4. Configura o serviço automático no Systemd (com XDG_RUNTIME_DIR para o pactl)
echo "[4/6] Configurando serviço automático no Systemd..."
sudo tee /etc/systemd/system/orelhao.service > /dev/null << SERVICE_EOF
[Unit]
Description=Servidor Orelhao Rock Jukebox & Karaoke
After=network.target

[Service]
User=$USUARIO_ATUAL
WorkingDirectory=$PASTA_PROJETO
Environment="PATH=$PASTA_PROJETO/venv/bin:$HOME/.deno/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
Environment="XDG_RUNTIME_DIR=/run/user/$USER_UID"
ExecStart=$PASTA_PROJETO/venv/bin/python $PASTA_PROJETO/app.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
SERVICE_EOF

sudo systemctl daemon-reload
sudo systemctl enable orelhao.service
sudo systemctl restart orelhao.service

# Configura permissão sem senha para desligar e reiniciar pelo painel/teclado
echo "Configurando permissão de energia (desligar/reiniciar)..."
echo "$USUARIO_ATUAL ALL=(ALL) NOPASSWD: /sbin/poweroff, /sbin/reboot, /usr/bin/systemctl poweroff, /usr/bin/systemctl reboot" | sudo tee /etc/sudoers.d/orelhao-power > /dev/null
sudo chmod 0440 /etc/sudoers.d/orelhao-power

# 5. Configura o Modo Quiosque no boot (com autoplay e sem pedir Keyring)
echo "[5/6] Configurando Modo Quiosque (Fullscreen) no Boot..."
mkdir -p "$HOME/.config/autostart"

NAVEGADOR=""
for cmd in chromium chromium-browser google-chrome; do
    if command -v "$cmd" &> /dev/null; then
        NAVEGADOR="$cmd"
        break
    fi
done

if [ -n "$NAVEGADOR" ]; then
    cat << DESKTOP_EOF > "$HOME/.config/autostart/orelhao-kiosk.desktop"
[Desktop Entry]
Type=Application
Name=Orelhao Kiosk
Exec=bash -c "sleep 4 && unclutter -idle 2 & $NAVEGADOR --kiosk --noerrdialogs --disable-infobars --password-store=basic --autoplay-policy=no-user-gesture-required --disable-features=PreloadMediaEngagementData,MediaEngagementBypassAutoplayPolicies http://localhost:5000"
X-GNOME-Autostart-enabled=true
DESKTOP_EOF
else
    echo "⚠️ Nenhum navegador Chromium/Chrome encontrado para o modo quiosque."
fi

IP_LOCAL=$(hostname -I 2>/dev/null | awk '{print $1}')
echo "=================================================="
echo "✅ INSTALAÇÃO / ATUALIZAÇÃO CONCLUÍDA!"
echo "=================================================="
echo "📺 Tela Principal : http://localhost:5000"
echo "📱 Painel Admin   : http://${IP_LOCAL:-SEU_IP}:5000/admin"
echo "=================================================="
