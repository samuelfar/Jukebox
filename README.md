# 🎸 Orelhão Rock — Jukebox & Karaokê

Sistema web local em **Flask** + **yt-dlp** para transformar um computador Linux (ou VM/mini-PC) em uma **Jukebox e Karaokê** em modo quiosque (*fullscreen*), com catálogo paginado, Auto-DJ e painel administrativo para celular.

## ✨ Recursos

- **Dois modos:** 📞 **Jukebox** (clipes/músicas) e 🎤 **Karaokê** (vídeos em tela cheia).
- **Auto-DJ Aleatório:** toca músicas do catálogo Jukebox automaticamente quando a fila estiver vazia.
- **Downloads em segundo plano:** baixa vídeos ou playlists inteiras via `yt-dlp` com controle de timeout.
- **Painel Admin (`/admin`):** adicione/remova músicas, envie imagem de fundo, ajuste opacidade, itens por página e ordem padrão.
- **Modo Quiosque no Boot:** abre automaticamente em tela cheia com o cursor oculto (`unclutter`).

## 🚀 Instalação Rápida (Universal)

Em uma máquina Linux (Debian, Ubuntu, Mint, Fedora, Arch ou openSUSE), execute:

```bash
curl -fsSL [https://raw.githubusercontent.com/samuelfar/Jukebox/main/install.sh](https://raw.githubusercontent.com/samuelfar/Jukebox/main/install.sh) | bash
```

O instalador irá:
1. Instalar dependências do sistema (`git`, `python3`, `venv`, `ffmpeg`, `unclutter`, `curl`).
2. Instalar automaticamente o **Chromium** (ou **Google Chrome** como fallback) caso a distro tenha apenas Firefox.
3. Clonar ou atualizar o repositório em `~/orelhao`.
4. Configurar o ambiente virtual Python com `flask` e `yt-dlp`.
5. Criar e iniciar o serviço `orelhao.service` no `systemd` e configurar o autostart em modo quiosque.

## ⌨️ Atalhos de Teclado (Tela Principal)

| Tecla | Ação |
| :--- | :--- |
| **`0–9`** | Digita o código da música |
| **`#`** ou **`Enter`** | Confirma e adiciona na fila |
| **`*`** ou **`Backspace`** | Apaga o último dígito |
| **`↑` / `↓`** (ou `PageUp`/`PageDown`) | Muda a página do catálogo |
| **`F2`** ou **`O`** | Alterna a ordenação (Código / A-Z Artista / A-Z Música) |
| **`F12`** | Alterna o modo (Gancho: Jukebox ↔ Karaokê) |

## 📱 Painel Administrativo

Acesse pelo celular ou outro dispositivo na mesma rede:

- **Endereço:** `http://IP_DA_MAQUINA:5000/admin`
- **PIN padrão:** `1977` *(recomenda-se alterar `SENHA_ADMIN` no `app.py` para uso em redes públicas)*

## 🔄 Como atualizar depois

Para puxar alterações novas do GitHub e reiniciar o servidor:

```bash
cd ~/orelhao && git pull && sudo systemctl restart orelhao.service
```
