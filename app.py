import os
import glob
import json
import time
import queue
import random
import shutil
import threading
import subprocess
from flask import Flask, render_template, request, jsonify, send_from_directory
from werkzeug.utils import secure_filename

app = Flask(__name__)

# ================= CONFIGURAÇÕES DO SISTEMA =================
SENHA_PADRAO_ADMIN = "1977"

BASE_DIR = os.path.expanduser("~/orelhao")
MIDIAS_DIR_PADRAO = os.path.join(BASE_DIR, "midias")
CATALOGO_FILE = os.path.join(BASE_DIR, "catalogo.json")
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
os.makedirs(MIDIAS_DIR_PADRAO, exist_ok=True)

CONFIG_PADRAO = {
    "senha_admin": SENHA_PADRAO_ADMIN,
    "interromper_ao_trocar_modo": False,
    "auto_dj_jukebox": True,
    "interromper_auto_dj": False,
    "qualidade_video": "720",       # '360', '480', '720', '1080', '2160' (4K)
    "timeout_download": 180,
    "normalizar_volume": False,     # Aplica loudnorm via ffmpeg ao baixar
    "modo_gancho": "alternar",      # 'alternar' (clique) ou 'segurar' (hold)
    "bg_image": "",
    "ordem_padrao": "codigo",       # 'codigo', 'az_artista', 'az_musica'
    "itens_por_pagina": 10,         # Quantidade de músicas visíveis no catálogo por página
    "proporcao_catalogo": 2.3,      # Altura relativa do catálogo vs fila (0.8 a 4.0)
    "opacidade_layout": 0.85,       # Transparência dos cards e fundo (0.15 a 1.00)
    "proporcao_video": "16/9",      # '16/9', '4/3', '1/1', '9/16', 'livre'
    "ajuste_video": "contain",      # 'contain' (sem corte) ou 'cover' (preenche tudo)
    "pasta_midias": MIDIAS_DIR_PADRAO,
    "teclas": {
        "pagina_prox": "ArrowDown",
        "pagina_ant": "ArrowUp",
        "ordem": "F2",
        "apagar": "Backspace",
        "confirmar": "Enter",
        "gancho": "F12",
        "num_0": "0",
        "num_1": "1",
        "num_2": "2",
        "num_3": "3",
        "num_4": "4",
        "num_5": "5",
        "num_6": "6",
        "num_7": "7",
        "num_8": "8",
        "num_9": "9",
        "desligar": "d",
        "reiniciar": "r"
    },
    "nomes_botoes": {
        "desligar": "PWR",
        "reiniciar": "RST",
        "pagina_prox": "↓",
        "pagina_ant": "↑",
        "ordem": "F2",
        "apagar": "*",
        "confirmar": "#",
        "gancho": "F12"
    }
}

def carregar_config():
    if not os.path.exists(CONFIG_FILE):
        salvar_config(CONFIG_PADRAO)
        return dict(CONFIG_PADRAO)
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    for k, v in CONFIG_PADRAO.items():
        if k not in cfg:
            cfg[k] = v
        elif isinstance(v, dict) and isinstance(cfg.get(k), dict):
            for sk, sv in v.items():
                if sk not in cfg[k]:
                    cfg[k][sk] = sv
    return cfg

def salvar_config(cfg):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)

CONFIG = carregar_config()

def verificar_senha(senha):
    return str(senha or "") == str(CONFIG.get("senha_admin", SENHA_PADRAO_ADMIN))

def obter_config_publica():
    cfg_pub = dict(CONFIG)
    cfg_pub.pop("senha_admin", None)
    return cfg_pub

def obter_pasta_midias():
    pasta = CONFIG.get("pasta_midias") or MIDIAS_DIR_PADRAO
    pasta = os.path.expanduser(pasta.strip())
    try:
        os.makedirs(pasta, exist_ok=True)
    except Exception:
        pasta = MIDIAS_DIR_PADRAO
        os.makedirs(pasta, exist_ok=True)
    return pasta
# ============================================================

MODO_ATUAL = "jukebox"
MODO_PENDENTE = None
FILA = []
MIDIA_ATUAL = None
PAUSADO = False
PLAY_SEQ = 0
LOCK = threading.Lock()
FILA_DOWNLOADS = queue.Queue()
CAPTURA_TECLA = {"acao": None, "ultima_tecla": None, "atualizado_em": 0}

def carregar_catalogo():
    if not os.path.exists(CATALOGO_FILE):
        inicial = {"jukebox": [], "karaoke": []}
        salvar_catalogo(inicial)
        return inicial
    with open(CATALOGO_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def salvar_catalogo(dados):
    with open(CATALOGO_FILE, "w", encoding="utf-8") as f:
        json.dump(dados, f, indent=2, ensure_ascii=False)

def limpar_arquivos_residuais(prefixo):
    pasta = obter_pasta_midias()
    for arq in glob.glob(os.path.join(pasta, f"{prefixo}*")):
        try:
            os.remove(arq)
        except Exception:
            pass

def remover_itens_catalogo(modo, codigos):
    codigos_set = set(codigos)
    cat = carregar_catalogo()
    cat[modo] = [x for x in cat.get(modo, []) if x["codigo"] not in codigos_set]
    salvar_catalogo(cat)
    for cod in codigos_set:
        limpar_arquivos_residuais(f"{modo}_{cod}")

def inicializar_fila_e_limpar_travados():
    with LOCK:
        cat = carregar_catalogo()
        alterado = False
        for modo in ["jukebox", "karaoke"]:
            nova_lista = []
            for item in cat.get(modo, []):
                st = item.get("status", "pronto")
                if st == "baixando":
                    limpar_arquivos_residuais(f"{modo}_{item['codigo']}")
                    alterado = True
                elif st == "pendente":
                    nova_lista.append(item)
                    FILA_DOWNLOADS.put((modo, item["codigo"], item["url"]))
                else:
                    nova_lista.append(item)
            cat[modo] = nova_lista
        if alterado:
            salvar_catalogo(cat)

def monitor_timeout_baixando():
    while True:
        time.sleep(5)
        with LOCK:
            limite = int(CONFIG.get("timeout_download", 180))
            agora = time.time()
            cat = carregar_catalogo()
            alterado = False
            for modo in ["jukebox", "karaoke"]:
                nova_lista = []
                for item in cat.get(modo, []):
                    if item.get("status") == "baixando":
                        inicio = item.get("inicio_download", agora)
                        if (agora - inicio) > (limite + 10):
                            limpar_arquivos_residuais(f"{modo}_{item['codigo']}")
                            alterado = True
                            continue
                    nova_lista.append(item)
                cat[modo] = nova_lista
            if alterado:
                salvar_catalogo(cat)

def normalizar_video_ffmpeg(caminho_entrada, timeout_atual):
    caminho_temp = caminho_entrada + ".norm.mp4"
    cmd_norm = [
        "ffmpeg", "-y", "-i", caminho_entrada,
        "-c:v", "copy",
        "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
        "-c:a", "aac", "-b:a", "192k",
        caminho_temp
    ]
    try:
        res = subprocess.run(cmd_norm, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout_atual)
        if res.returncode == 0 and os.path.exists(caminho_temp):
            shutil.move(caminho_temp, caminho_entrada)
            return True
    except Exception:
        pass
    if os.path.exists(caminho_temp):
        try:
            os.remove(caminho_temp)
        except Exception:
            pass
    return False

def worker_downloads():
    while True:
        modo, codigo, url = FILA_DOWNLOADS.get()

        with LOCK:
            cat = carregar_catalogo()
            item_encontrado = None
            for item in cat.get(modo, []):
                if item["codigo"] == codigo:
                    item_encontrado = item
                    break

            if not item_encontrado or item_encontrado.get("status") != "pendente":
                FILA_DOWNLOADS.task_done()
                continue

            item_encontrado["status"] = "baixando"
            item_encontrado["inicio_download"] = time.time()
            salvar_catalogo(cat)
            timeout_atual = int(CONFIG.get("timeout_download", 180))
            pasta_destino = obter_pasta_midias()
            normalizar = bool(CONFIG.get("normalizar_volume", False))
            qualidade = str(CONFIG.get("qualidade_video", "720")).strip()
            if qualidade not in ["360", "480", "720", "1080", "2160"]:
                qualidade = "720"

        prefixo = f"{modo}_{codigo}"
        nome_arquivo = f"{prefixo}.mp4"
        caminho_saida = os.path.join(pasta_destino, nome_arquivo)

        cmd = [
            "yt-dlp",
            "-f", f"bestvideo[height<={qualidade}][ext=mp4]+bestaudio[ext=m4a]/best[height<={qualidade}][ext=mp4]/best",
            "--merge-output-format", "mp4",
            "-o", caminho_saida,
            "--no-playlist",
            url
        ]

        sucesso = False
        try:
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout_atual)
            if res.returncode == 0 and os.path.exists(caminho_saida):
                if normalizar:
                    normalizar_video_ffmpeg(caminho_saida, timeout_atual)
                sucesso = True
            else:
                print(f"[ERRO DOWNLOAD] {codigo} - {res.stderr.decode('utf-8', errors='ignore')}")
        except Exception as e:
            print(f"[EXCECAO DOWNLOAD] {codigo} - {e}")

        with LOCK:
            if sucesso:
                cat = carregar_catalogo()
                for item in cat.get(modo, []):
                    if item["codigo"] == codigo:
                        item["status"] = "pronto"
                        item["arquivo"] = nome_arquivo
                        item.pop("inicio_download", None)
                        break
                salvar_catalogo(cat)
            else:
                remover_itens_catalogo(modo, [codigo])

        FILA_DOWNLOADS.task_done()

def _escolher_descricao_audio(item, nome):
    desc = item.get("description")
    if desc and str(desc).strip().lower() not in ["", "null", "(null)", "none"]:
        return str(desc).strip()
    props = item.get("properties") or {}
    for chave in ["node.description", "device.description", "node.nick", "device.product.name"]:
        val = props.get(chave)
        if val and str(val).strip().lower() not in ["", "null", "(null)", "none"]:
            return str(val).strip()
    if "hdmi" in nome.lower():
        return "Saída HDMI"
    if "analog" in nome.lower():
        return "Som Interno / P2 (Analógico)"
    if "usb" in nome.lower():
        return "Áudio USB"
    return nome

def listar_dispositivos_audio(tipo):
    """tipo: 'sinks' (saídas) ou 'sources' (entradas/mic)"""
    dispositivos = []
    padrao = ""
    env_en = dict(os.environ, LC_ALL="C", LANG="C")

    try:
        res_def = subprocess.run(
            ["pactl", f"get-default-{'sink' if tipo == 'sinks' else 'source'}"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=5, env=env_en
        )
        if res_def.returncode == 0:
            padrao = res_def.stdout.strip()

        res_json = subprocess.run(
            ["pactl", "-f", "json", "list", tipo],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=5, env=env_en
        )
        if res_json.returncode == 0 and res_json.stdout.strip().startswith("["):
            dados = json.loads(res_json.stdout)
            for item in dados:
                nome = item.get("name", "")
                if not nome or (tipo == "sources" and ".monitor" in nome):
                    continue
                vol_pct = 100
                vol_obj = item.get("volume") or {}
                if isinstance(vol_obj, dict) and vol_obj:
                    primeiro_canal = next(iter(vol_obj.values()), {})
                    pct_str = str(primeiro_canal.get("value_percent", "100%")).replace("%", "").strip()
                    if pct_str.isdigit():
                        vol_pct = int(pct_str)
                dispositivos.append({
                    "name": nome,
                    "description": _escolher_descricao_audio(item, nome),
                    "volume": vol_pct,
                    "mute": bool(item.get("mute", False))
                })
            return dispositivos, padrao
    except Exception as e:
        print(f"[ERRO AUDIO] {e}")
    return dispositivos, padrao

        # 2. Fallback em texto com LC_ALL=C (sempre em inglês)
        res = subprocess.run(
            ["pactl", "list", tipo],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=5, env=env_en
        )
        if res.returncode != 0:
            return dispositivos, padrao

        atual = {}
        for linha in res.stdout.splitlines():
            txt = linha.strip()
            if txt.startswith("Name:"):
                if atual.get("name"):
                    if not (tipo == "sources" and ".monitor" in atual["name"]):
                        dispositivos.append(atual)
                atual = {"name": txt.split("Name:", 1)[1].strip(), "description": "", "volume": 100, "mute": False}
            elif txt.startswith("Description:") and atual:
                atual["description"] = txt.split("Description:", 1)[1].strip()
            elif txt.startswith("Mute:") and atual:
                atual["mute"] = "yes" in txt.lower()
            elif txt.startswith("Volume:") and atual and "%" in txt:
                try:
                    parte_pct = txt.split("%", 1)[0].split("/")[-1].strip()
                    atual["volume"] = int(parte_pct)
                except Exception:
                    pass

        if atual.get("name"):
            if not (tipo == "sources" and ".monitor" in atual["name"]):
                dispositivos.append(atual)
    except Exception as e:
        print(f"[ERRO AUDIO] {e}")
    return dispositivos, padrao

inicializar_fila_e_limpar_travados()
threading.Thread(target=worker_downloads, daemon=True).start()
threading.Thread(target=monitor_timeout_baixando, daemon=True).start()

def avancar_proxima_midia():
    global MODO_ATUAL, MODO_PENDENTE, MIDIA_ATUAL, PAUSADO, PLAY_SEQ
    MIDIA_ATUAL = None
    PAUSADO = False

    if MODO_PENDENTE is not None:
        MODO_ATUAL = MODO_PENDENTE
        MODO_PENDENTE = None

    proximo = None
    for i, item in enumerate(FILA):
        if item["modo"] == MODO_ATUAL:
            proximo = FILA.pop(i)
            break

    if proximo:
        PLAY_SEQ += 1
        proximo["play_id"] = PLAY_SEQ
        MIDIA_ATUAL = proximo
    elif MODO_ATUAL == "jukebox" and CONFIG["auto_dj_jukebox"]:
        cat = [x for x in carregar_catalogo().get("jukebox", []) if x.get("status") == "pronto"]
        if cat:
            PLAY_SEQ += 1
            sorteada = dict(random.choice(cat))
            sorteada["modo"] = "jukebox"
            sorteada["nome"] = f"[Auto-DJ] {sorteada['nome']}"
            sorteada["play_id"] = PLAY_SEQ
            MIDIA_ATUAL = sorteada

def aplicar_mudanca_modo(novo_modo):
    global MODO_ATUAL, MODO_PENDENTE
    if CONFIG["interromper_ao_trocar_modo"] or MIDIA_ATUAL is None:
        MODO_ATUAL = novo_modo
        MODO_PENDENTE = None
        avancar_proxima_midia()
        return f"Modo alterado para {novo_modo.upper()}!"
    else:
        if novo_modo == MODO_ATUAL:
            MODO_PENDENTE = None
            return f"Transição cancelada. Mantendo {MODO_ATUAL.upper()}."
        else:
            MODO_PENDENTE = novo_modo
            return f"Aguardando vídeo acabar para mudar para {novo_modo.upper()}..."

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/midia/<path:filename>")
def servir_midia(filename):
    return send_from_directory(obter_pasta_midias(), filename)

@app.route("/estado")
def estado():
    with LOCK:
        if MIDIA_ATUAL is None and not PAUSADO and (FILA or (MODO_ATUAL == "jukebox" and CONFIG["auto_dj_jukebox"])):
            avancar_proxima_midia()

        modo_exibicao = MODO_PENDENTE if MODO_PENDENTE else MODO_ATUAL
        cat = [x for x in carregar_catalogo().get(modo_exibicao, []) if x.get("status") == "pronto"]

        return jsonify({
            "modo": modo_exibicao,
            "captura_acao": CAPTURA_TECLA["acao"],
            "aguardando_transicao": MODO_PENDENTE is not None,
            "catalogo": cat,
            "midia_atual": MIDIA_ATUAL,
            "pausado": PAUSADO,
            "fila": [f"{x['codigo']} - {x['nome']} ({x['modo']})" for x in FILA],
            "config": obter_config_publica()
        })

@app.route("/midia_finalizada", methods=["POST"])
def midia_finalizada():
    with LOCK:
        avancar_proxima_midia()
        return jsonify({"status": "ok"})

@app.route("/alternar_gancho", methods=["POST"])
def alternar_gancho():
    with LOCK:
        modo_base = MODO_PENDENTE if MODO_PENDENTE else MODO_ATUAL
        novo_modo = "karaoke" if modo_base == "jukebox" else "jukebox"
        msg = aplicar_mudanca_modo(novo_modo)
        return jsonify({"mensagem": msg})

@app.route("/definir_modo", methods=["POST"])
def definir_modo():
    novo_modo = (request.json or {}).get("modo", "")
    if novo_modo not in ["jukebox", "karaoke"]:
        return jsonify({"erro": "Modo inválido"}), 400
    with LOCK:
        if MODO_ATUAL == novo_modo and MODO_PENDENTE is None:
            return jsonify({"mensagem": f"Modo {novo_modo.upper()} já ativo."})
        msg = aplicar_mudanca_modo(novo_modo)
        return jsonify({"mensagem": msg})

@app.route("/tocar", methods=["POST"])
def tocar():
    global MIDIA_ATUAL, PAUSADO, PLAY_SEQ
    codigo_bruto = str(request.json.get("codigo", "")).strip()
    if not codigo_bruto.isdigit():
        return jsonify({"status": "erro", "mensagem": "Digite um código numérico válido"})
    codigo_num = int(codigo_bruto)

    with LOCK:
        modo_alvo = MODO_PENDENTE if MODO_PENDENTE else MODO_ATUAL
        cat = [x for x in carregar_catalogo().get(modo_alvo, []) if x.get("status") == "pronto"]

        for item in cat:
            cod_item = str(item.get("codigo", "")).strip()
            if cod_item.isdigit() and int(cod_item) == codigo_num:
                pedido = dict(item)
                pedido["modo"] = modo_alvo
                tocando_auto_dj = MIDIA_ATUAL and "[Auto-DJ]" in MIDIA_ATUAL["nome"]

                if tocando_auto_dj and CONFIG["interromper_auto_dj"] and modo_alvo == "jukebox":
                    PAUSADO = False
                    PLAY_SEQ += 1
                    pedido["play_id"] = PLAY_SEQ
                    MIDIA_ATUAL = pedido
                    return jsonify({"status": "ok", "mensagem": f"Tocando agora: {pedido['nome']}"})
                elif MIDIA_ATUAL is None and modo_alvo == MODO_ATUAL:
                    PAUSADO = False
                    PLAY_SEQ += 1
                    pedido["play_id"] = PLAY_SEQ
                    MIDIA_ATUAL = pedido
                    return jsonify({"status": "ok", "mensagem": f"Tocando agora: {pedido['nome']}"})
                else:
                    FILA.append(pedido)
                    return jsonify({"status": "ok", "mensagem": f"Na fila: {pedido['nome']}"})

        return jsonify({"status": "erro", "mensagem": "Código não encontrado ou ainda baixando"})

@app.route("/toggle_config", methods=["POST"])
def toggle_config():
    global MIDIA_ATUAL
    dados = request.json
    chave = dados.get("chave")
    valor = dados.get("valor")
    with LOCK:
        if chave in CONFIG and chave != "senha_admin":
            if valor is not None:
                CONFIG[chave] = valor
            else:
                CONFIG[chave] = not CONFIG[chave]
            salvar_config(CONFIG)

            if chave == "auto_dj_jukebox" and not CONFIG[chave]:
                if MIDIA_ATUAL and "[Auto-DJ]" in MIDIA_ATUAL["nome"]:
                    MIDIA_ATUAL = None
        return jsonify({"config": obter_config_publica()})

@app.route("/salvar_configs_lote", methods=["POST"])
def salvar_configs_lote():
    dados = request.json
    if not verificar_senha(dados.get("senha")):
        return jsonify({"erro": "Senha incorreta"}), 401
    novas = dados.get("configs", {})
    with LOCK:
        for k, v in novas.items():
            if k in CONFIG and k != "senha_admin":
                CONFIG[k] = v
        salvar_config(CONFIG)
    return jsonify({"status": "ok", "config": obter_config_publica()})

@app.route("/admin")
def admin_page():
    return render_template("admin.html")

@app.route("/api/admin/dados", methods=["POST"])
def admin_dados():
    if not verificar_senha(request.json.get("senha")):
        return jsonify({"erro": "Senha incorreta"}), 401
    with LOCK:
        return jsonify({
            "catalogo": carregar_catalogo(),
            "config": obter_config_publica(),
            "midia_atual": MIDIA_ATUAL,
            "pausado": PAUSADO,
            "modo_atual": MODO_ATUAL,
            "fila": [{"codigo": x["codigo"], "nome": x["nome"], "modo": x["modo"]} for x in FILA]
        })

@app.route("/api/admin/alterar_senha", methods=["POST"])
def admin_alterar_senha():
    dados = request.json
    if not verificar_senha(dados.get("senha")):
        return jsonify({"erro": "Senha atual incorreta"}), 401
    nova_senha = (dados.get("nova_senha") or "").strip()
    if len(nova_senha) < 4:
        return jsonify({"erro": "A nova senha deve ter pelo menos 4 caracteres."}), 400
    with LOCK:
        CONFIG["senha_admin"] = nova_senha
        salvar_config(CONFIG)
    return jsonify({"status": "ok"})

@app.route("/api/admin/player", methods=["POST"])
def admin_player():
    global PAUSADO, MIDIA_ATUAL
    dados = request.json
    if not verificar_senha(dados.get("senha")):
        return jsonify({"erro": "Senha incorreta"}), 401

    acao = dados.get("acao")
    with LOCK:
        if acao == "toggle_pause":
            if MIDIA_ATUAL is not None:
                PAUSADO = not PAUSADO
        elif acao == "proxima":
            avancar_proxima_midia()
        elif acao == "parar":
            MIDIA_ATUAL = None
            PAUSADO = True
        elif acao == "remover_fila":
            idx = dados.get("indice")
            if isinstance(idx, int) and 0 <= idx < len(FILA):
                FILA.pop(idx)
        elif acao == "mover_fila_topo":
            idx = dados.get("indice")
            if isinstance(idx, int) and 0 < idx < len(FILA):
                item = FILA.pop(idx)
                FILA.insert(0, item)
        elif acao == "limpar_fila":
            FILA.clear()

    return jsonify({"status": "ok", "pausado": PAUSADO, "midia_atual": MIDIA_ATUAL})

@app.route("/api/admin/editar_item", methods=["POST"])
def admin_editar_item():
    dados = request.json
    if not verificar_senha(dados.get("senha")):
        return jsonify({"erro": "Senha incorreta"}), 401

    modo = dados.get("modo")
    codigo = (dados.get("codigo") or "").strip()
    novo_nome = (dados.get("nome") or "").strip()
    if modo not in ["jukebox", "karaoke"] or not codigo or not novo_nome:
        return jsonify({"erro": "Dados inválidos."}), 400

    with LOCK:
        cat = carregar_catalogo()
        encontrado = False
        for item in cat.get(modo, []):
            if item["codigo"] == codigo:
                item["nome"] = novo_nome
                encontrado = True
                break
        if not encontrado:
            return jsonify({"erro": "Música não encontrada."}), 404
        salvar_catalogo(cat)
    return jsonify({"status": "ok", "nome": novo_nome})

@app.route("/api/admin/salvar_pasta_midias", methods=["POST"])
def admin_salvar_pasta_midias():
    dados = request.json
    if not verificar_senha(dados.get("senha")):
        return jsonify({"erro": "Senha incorreta"}), 401

    nova_pasta = os.path.expanduser((dados.get("pasta_midias") or "").strip())
    if not nova_pasta:
        return jsonify({"erro": "Informe um caminho válido."}), 400

    try:
        os.makedirs(nova_pasta, exist_ok=True)
        teste = os.path.join(nova_pasta, ".teste_escrita")
        with open(teste, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(teste)
    except Exception as e:
        return jsonify({"erro": f"Sem permissão ou caminho inválido: {e}"}), 400

    with LOCK:
        CONFIG["pasta_midias"] = nova_pasta
        salvar_config(CONFIG)

    return jsonify({"status": "ok", "pasta_midias": nova_pasta})

@app.route("/api/admin/adicionar", methods=["POST"])
def admin_adicionar():
    dados = request.json
    if not verificar_senha(dados.get("senha")):
        return jsonify({"erro": "Senha incorreta"}), 401

    modo = dados.get("modo")
    nome_manual = dados.get("nome", "").strip()
    url = dados.get("url", "").strip()

    if not url:
        return jsonify({"erro": "Cole o link do vídeo ou playlist"}), 400

    try:
        cmd_info = ["yt-dlp", "--flat-playlist", "--dump-single-json", url]
        res = subprocess.run(cmd_info, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        if res.returncode != 0:
            return jsonify({"erro": "Não foi possível ler o link informado."}), 400
        info = json.loads(res.stdout.decode("utf-8"))
    except Exception:
        return jsonify({"erro": "Tempo esgotado ou link inválido."}), 400

    itens_para_adicionar = []
    if "entries" in info and info["entries"]:
        for entry in info["entries"]:
            if not entry:
                continue
            vid_id = entry.get("id")
            vid_url = entry.get("webpage_url") or entry.get("url")
            if vid_url and not vid_url.startswith("http") and vid_id:
                vid_url = "https://www.youtube.com/watch?v=" + vid_id
            titulo = entry.get("title") or "Faixa sem título"
            if vid_url and "[Private video]" not in titulo and "[Deleted video]" not in titulo:
                itens_para_adicionar.append((titulo, vid_url))
    else:
        titulo = nome_manual if nome_manual else (info.get("title") or "Música sem título")
        itens_para_adicionar.append((titulo, url))

    if not itens_para_adicionar:
        return jsonify({"erro": "Nenhum vídeo válido encontrado nesse link."}), 400

    adicionados = []
    ignorados = 0
    with LOCK:
        cat = carregar_catalogo()
        lista = cat.get(modo, [])
        codigos_usados = {int(x["codigo"]) for x in lista if x["codigo"].isdigit()}
        nomes_existentes = {x["nome"].strip().lower() for x in lista}
        urls_existentes = {x["url"].strip() for x in lista}

        for titulo, vid_url in itens_para_adicionar:
            titulo_limpo = titulo.strip()
            if titulo_limpo.lower() in nomes_existentes or vid_url.strip() in urls_existentes:
                ignorados += 1
                continue

            # Prioriza o menor código vago (ex: músicas deletadas)
            novo_num = 1
            while novo_num in codigos_usados:
                novo_num += 1
            codigos_usados.add(novo_num)
            novo_codigo = str(novo_num).zfill(3)

            lista.append({
                "codigo": novo_codigo,
                "nome": titulo_limpo,
                "url": vid_url,
                "status": "pendente",
                "arquivo": ""
            })
            nomes_existentes.add(titulo_limpo.lower())
            urls_existentes.add(vid_url.strip())
            adicionados.append(novo_codigo)
            FILA_DOWNLOADS.put((modo, novo_codigo, vid_url))

        cat[modo] = sorted(lista, key=lambda x: int(x["codigo"]) if str(x["codigo"]).isdigit() else 0)
        salvar_catalogo(cat)

    return jsonify({
        "status": "ok",
        "quantidade": len(adicionados),
        "ignorados": ignorados,
        "codigos": adicionados
    })

@app.route("/api/admin/remover_lote", methods=["POST"])
def admin_remover_lote():
    dados = request.json
    if not verificar_senha(dados.get("senha")):
        return jsonify({"erro": "Senha incorreta"}), 401

    modo = dados.get("modo")
    codigos = dados.get("codigos", [])

    with LOCK:
        remover_itens_catalogo(modo, codigos)

    return jsonify({"status": "ok"})

@app.route("/api/admin/remover_pendentes", methods=["POST"])
def admin_remover_pendentes():
    dados = request.json
    if not verificar_senha(dados.get("senha")):
        return jsonify({"erro": "Senha incorreta"}), 401

    with LOCK:
        cat = carregar_catalogo()
        removidos = 0
        for modo in ["jukebox", "karaoke"]:
            pendentes = [x["codigo"] for x in cat.get(modo, []) if x.get("status") == "pendente"]
            if pendentes:
                removidos += len(pendentes)
                remover_itens_catalogo(modo, pendentes)

    return jsonify({"status": "ok", "removidos": removidos})

@app.route("/api/admin/upload_bg", methods=["POST"])
def admin_upload_bg():
    if not verificar_senha(request.form.get("senha")):
        return jsonify({"erro": "Senha incorreta"}), 401

    arquivo = request.files.get("imagem")
    if not arquivo or arquivo.filename == "":
        return jsonify({"erro": "Nenhuma imagem selecionada"}), 400

    ext = os.path.splitext(secure_filename(arquivo.filename))[1].lower()
    if ext not in [".jpg", ".jpeg", ".png", ".webp", ".gif"]:
        return jsonify({"erro": "Formato inválido. Use JPG, PNG ou WEBP."}), 400

    with LOCK:
        limpar_arquivos_residuais("custom_bg_")
        nome_salvo = f"custom_bg_{int(time.time())}{ext}"
        caminho = os.path.join(obter_pasta_midias(), nome_salvo)
        arquivo.save(caminho)
        CONFIG["bg_image"] = nome_salvo
        salvar_config(CONFIG)

    return jsonify({"status": "ok", "bg_image": nome_salvo})

@app.route("/api/admin/remover_bg", methods=["POST"])
def admin_remover_bg():
    if not verificar_senha(request.json.get("senha")):
        return jsonify({"erro": "Senha incorreta"}), 401
    with LOCK:
        limpar_arquivos_residuais("custom_bg_")
        CONFIG["bg_image"] = ""
        salvar_config(CONFIG)
    return jsonify({"status": "ok"})

@app.route("/api/admin/audio_listar", methods=["POST"])
def admin_audio_listar():
    if not verificar_senha(request.json.get("senha")):
        return jsonify({"erro": "Senha incorreta"}), 401
    sinks, sink_padrao = listar_dispositivos_audio("sinks")
    sources, source_padrao = listar_dispositivos_audio("sources")
    return jsonify({
        "sinks": sinks,
        "sink_padrao": sink_padrao,
        "sources": sources,
        "source_padrao": source_padrao
    })

@app.route("/api/admin/audio_aplicar", methods=["POST"])
def admin_audio_aplicar():
    dados = request.json
    if not verificar_senha(dados.get("senha")):
        return jsonify({"erro": "Senha incorreta"}), 401

    tipo = dados.get("tipo")
    nome = (dados.get("nome") or "").strip()
    volume = dados.get("volume")
    mute = dados.get("mute")

    if tipo not in ["sink", "source"] or not nome:
        return jsonify({"erro": "Parâmetros inválidos."}), 400

    env_en = dict(os.environ, LC_ALL="C", LANG="C")
    try:
        subprocess.run(["pactl", f"set-default-{tipo}", nome], check=True, timeout=5, env=env_en)

        # Move imediatamente o áudio que já está tocando (ex: Chromium) para a nova saída
        if tipo == "sink":
            res_inputs = subprocess.run(
                ["pactl", "list", "short", "sink-inputs"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=5, env=env_en
            )
            if res_inputs.returncode == 0:
                for linha in res_inputs.stdout.splitlines():
                    partes = linha.split()
                    if partes and partes[0].isdigit():
                        subprocess.run(
                            ["pactl", "move-sink-input", partes[0], nome],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5, env=env_en
                        )

        if volume is not None:
            vol_int = max(0, min(150, int(volume)))
            subprocess.run(["pactl", f"set-{tipo}-volume", nome, f"{vol_int}%"], check=True, timeout=5, env=env_en)
        if mute is not None:
            subprocess.run(["pactl", f"set-{tipo}-mute", nome, "1" if mute else "0"], check=True, timeout=5, env=env_en)
        return jsonify({"status": "ok"})
    except Exception as e:
        return jsonify({"erro": f"Falha ao aplicar áudio: {e}"}), 400

@app.route("/api/admin/iniciar_captura_remota", methods=["POST"])
def admin_iniciar_captura_remota():
    dados = request.json
    if not verificar_senha(dados.get("senha")):
        return jsonify({"erro": "Senha incorreta"}), 401
    with LOCK:
        CAPTURA_TECLA["acao"] = dados.get("acao")
        CAPTURA_TECLA["ultima_tecla"] = None
        CAPTURA_TECLA["atualizado_em"] = time.time()
    return jsonify({"status": "ok", "captura": CAPTURA_TECLA})

@app.route("/api/admin/status_captura_remota", methods=["POST"])
def admin_status_captura_remota():
    if not verificar_senha(request.json.get("senha")):
        return jsonify({"erro": "Senha incorreta"}), 401
    with LOCK:
        return jsonify(CAPTURA_TECLA)

@app.route("/api/registrar_tecla_capturada", methods=["POST"])
def registrar_tecla_capturada():
    dados = request.json
    tecla = dados.get("tecla")
    with LOCK:
        if CAPTURA_TECLA["acao"] and tecla:
            CAPTURA_TECLA["ultima_tecla"] = tecla
            CAPTURA_TECLA["acao"] = None
            CAPTURA_TECLA["atualizado_em"] = time.time()
            return jsonify({"status": "ok", "tecla": tecla})
    return jsonify({"status": "ignorado"})

def executar_acao_energia(acao):
    if acao == "desligar":
        subprocess.Popen(["sudo", "-n", "systemctl", "poweroff"])
    elif acao == "reiniciar":
        subprocess.Popen(["sudo", "-n", "systemctl", "reboot"])

@app.route("/api/admin/energia", methods=["POST"])
def admin_energia():
    dados = request.json or {}
    if not verificar_senha(dados.get("senha")):
        return jsonify({"erro": "Senha incorreta"}), 401
    acao = dados.get("acao")
    if acao not in ["desligar", "reiniciar"]:
        return jsonify({"erro": "Ação inválida"}), 400
    executar_acao_energia(acao)
    return jsonify({"status": "ok", "mensagem": f"Executando {acao}..."})

@app.route("/acao_energia_tecla", methods=["POST"])
def acao_energia_tecla():
    acao = (request.json or {}).get("acao")
    if acao not in ["desligar", "reiniciar"]:
        return jsonify({"erro": "Ação inválida"}), 400
    executar_acao_energia(acao)
    return jsonify({"status": "ok", "mensagem": f"Executando {acao}..."})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
