import os
import time
import snap7
from snap7.util import get_bool
from datetime import datetime

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

# =============================
# ⚙️ Inicialização do Django
# =============================



from producao.models import ParadasLinha, MotivosParadas

# =============================
# ⚙️ Configuração do PLC
# =============================
PLC_IP = "192.168.0.1"
RACK = 0
SLOT = 3
DB_NUMBER = 8
BYTE_INDEX = 52
BIT_INDEX = 3

SLEEP_TIME = 0.5
CONFIRM_READS = 2

LINHA_NOME = "slitter"

# Canal WebSocket
channel_layer = get_channel_layer()


# =============================
# 🔔 WebSocket
# =============================
def notify_frontend(evento, dados):
    if channel_layer is None:
        return
    try:
        async_to_sync(channel_layer.group_send)(
            "paradas",
            {"type": "send_update", "data": {"evento": evento, **dados}},
        )
    except Exception as e:
        print(f"⚠️ Erro ao notificar frontend: {e}")


# =============================
# 🔒 Fecha paradas abertas
# =============================
def fechar_paradas_abertas(nome_linha, inicio_nova_parada):
    paradas_abertas = ParadasLinha.objects.filter(
        nome_linha=nome_linha,
        fim_parada__isnull=True
    )

    for parada in paradas_abertas:
        # evita fechar a própria parada
        if parada.inicio_parada == inicio_nova_parada:
            continue

        MotivosParadas.objects.create(
            nome_linha=parada.nome_linha,
            inicio_parada=parada.inicio_parada,
            fim_parada=inicio_nova_parada,
            motivo="Erro de rede"
        )
        parada.delete()


# =============================
# 🚦 Loop principal
# =============================
def main():
    client = snap7.client.Client()

    last_state = None
    stable_state = None
    confirm_count = 0

    while True:
        try:
            # -----------------------------
            # 🔌 Conexão PLC
            # -----------------------------
            if not client.get_connected():
                print(f"🔌 Conectando ao PLC {PLC_IP}...")
                client.connect(PLC_IP, RACK, SLOT)

                if not client.get_connected():
                    print("❌ Falha ao conectar no PLC")
                    time.sleep(3)
                    continue

                print("✅ Conectado ao PLC")
                notify_frontend("conectado", {"ip": PLC_IP})

                # leitura inicial
                data = client.db_read(DB_NUMBER, BYTE_INDEX, 1)
                last_state = get_bool(data, 0, BIT_INDEX)
                stable_state = last_state
                confirm_count = 0

                print(f"🔍 Estado inicial: {'RODANDO' if last_state else 'PARADO'}")

            # -----------------------------
            # 🔄 Leitura contínua
            # -----------------------------
            data = client.db_read(DB_NUMBER, BYTE_INDEX, 1)
            current_state = get_bool(data, 0, BIT_INDEX)

            if current_state == stable_state:
                confirm_count = 0
            else:
                confirm_count += 1

                if confirm_count >= CONFIRM_READS:
                    confirm_count = 0
                    last_state, stable_state = stable_state, current_state

                    # 🔴 PAROU
                    if last_state is True and current_state is False:
                        inicio = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                        fechar_paradas_abertas(LINHA_NOME, inicio)

                        ParadasLinha.objects.create(
                            nome_linha=LINHA_NOME,
                            inicio_parada=inicio,
                            fim_parada=None
                        )

                        print(f"🔴 {LINHA_NOME} PAROU às {inicio}")
                        notify_frontend("inicio_parada", {
                            "linha": LINHA_NOME,
                            "inicio": inicio
                        })

                    # 🟢 VOLTOU
                    elif last_state is False and current_state is True:
                        fim = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                        parada_aberta = ParadasLinha.objects.filter(
                            nome_linha=LINHA_NOME,
                            fim_parada__isnull=True
                        ).order_by("-inicio_parada").first()

                        if parada_aberta:
                            parada_aberta.fim_parada = fim
                            parada_aberta.save()

                            print(f"🟢 {LINHA_NOME} VOLTOU às {fim}")
                            notify_frontend("fim_parada", {
                                "linha": LINHA_NOME,
                                "fim": fim
                            })

            time.sleep(SLEEP_TIME)

        except Exception as e:
            print(f"⚠️ Erro na leitura do PLC: {e}")
            notify_frontend("erro", {"mensagem": str(e)})
            time.sleep(2)

        finally:
            if client.get_connected():
                try:
                    client.disconnect()
                    print("🔌 PLC desconectado, tentando reconectar...")
                except Exception:
                    pass
                time.sleep(2)


# =============================
# ▶️ Start
# =============================
if __name__ == "__main__":
    main()
