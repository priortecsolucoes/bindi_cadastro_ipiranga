"""GET_DATA — programações a agendar no Portal Ipiranga (WAAgendamento): por
padrão, as viagens planejadas no Portal Bindi Log, uma programação por viagem;
PROGRAMACOES_PATH (JSON local, formato em programacoes.example.json) é um
override manual para testes. Depois dos agendamentos novos vem a fila de edição
(GET /api/rpa/ipiranga/edicoes): viagens já agendadas que o usuário alterou e
liberou de novo, com o que mudou desde o último agendamento ("changes"). Nunca
escreve."""

import json
from datetime import date
from typing import Dict, List, Optional

from Framework.InitModule import BotConfig
from Framework.RPAFrameworkException import RPAFrameworkException
from Utils.PortalClient import fetch_deletion_requests, fetch_edit_trips, fetch_planned_trips
from Utils.TextUtils import normalize_text

REQUIRED_JSON_FIELDS = ("base_retiro", "placa", "motorista", "horario", "pedidos")


def get_data(config: BotConfig) -> List[dict]:
    """Cada item tem "pickup_base", "plate", "driver", "schedule_time",
    "load_date" (dd/mm/aaaa ou None = hoje) e "orders" (lista de
    {"number", "compartments": {nº compartimento: produto}}). Itens do portal
    também trazem "trip_id" e, em cada pedido, "order_id" - usados para
    devolver o resultado do agendamento."""
    if config.schedules_path:
        return _load_from_json(config.schedules_path)

    trips = fetch_planned_trips(config.portal_api_url, config.portal_api_token, config.portal_pending_days)
    items = [item for item in (_build_trip_item(config, trip) for trip in trips) if item]
    print(f"[OK] {len(items)} programação(ões) a agendar na Ipiranga.")

    edit_items: List[dict] = []
    for trip in fetch_edit_trips(config.portal_api_url, config.portal_api_token):
        item = _build_trip_item(config, trip)
        if not item:
            continue
        item.update(
            {
                "is_edit": True,
                "edit_request_id": trip["editRequestId"],
                "scheduling_id": str(trip.get("distributorReference") or "").strip(),
                # Horário que a Ipiranga aceitou no último agendamento (nulo = carregamento alterado depois).
                "distributor_scheduled_time": trip.get("distributorScheduledTime"),
                # Usuário do portal que liberou a viagem alterada: vai na justificativa da edição.
                "edit_requested_by": trip.get("editRequestedBy"),
                "changes": _edit_changes(trip.get("previous"), item),
            }
        )
        edit_items.append(item)
    print(f"[OK] {len(edit_items)} agendamento(s) a editar na Ipiranga.")

    deletion_items: List[dict] = []
    for deletion in fetch_deletion_requests(config.portal_api_url, config.portal_api_token):
        deletion_items.append(
            {
                "is_deletion": True,
                "deletion_request_id": deletion["deletionRequestId"],
                "trip_id": deletion.get("tripId"),
                "scheduling_id": str(deletion.get("distributorReference") or "").strip(),
                "pickup_base": config.pickup_base,
                "plate": _normalize_plate(deletion.get("tractorPlate") or ""),
                "driver": "",
                "schedule_time": "",
                "load_date": _format_date(deletion["loadDate"]),
                "orders": [],
                # Usuário do portal que excluiu o quadro: vai na justificativa da exclusão.
                "requested_by": deletion.get("requestedBy"),
            }
        )
    print(f"[OK] {len(deletion_items)} agendamento(s) a excluir na Ipiranga.")
    return items + edit_items + deletion_items


def _build_trip_item(config: BotConfig, trip: dict) -> Optional[dict]:
    trip_id = trip.get("tripId")
    if not trip.get("driverName"):
        print(f"[AVISO] Viagem {trip_id}: portal não informou o motorista da carga - ignorada.")
        return None

    orders = []
    for order in trip.get("orders", []):
        compartments = {
            str(compartment["number"]): item["productName"]
            for item in order.get("items", [])
            for compartment in item.get("compartments", [])
        }
        if not compartments:
            print(f"[AVISO] Viagem {trip_id}, pedido {order.get('orderNumber')}: sem compartimentos - ignorado.")
            continue
        orders.append(
            {
                "order_id": order["orderId"],
                "number": str(order["distributorOrderNumber"]).strip(),
                "compartments": compartments,
                # Item do pedido de cada compartimento: erro de um produto (ex.: sem saldo)
                # vai ao portal só para os compartimentos dele.
                "item_ids": {
                    str(compartment["number"]): item["orderItemId"]
                    for item in order.get("items", [])
                    for compartment in item.get("compartments", [])
                },
            }
        )
    if not orders:
        print(f"[AVISO] Viagem {trip_id}: nenhum pedido com compartimentos - ignorada.")
        return None

    return {
        "trip_id": trip_id,
        "pickup_base": config.pickup_base,
        "plate": _normalize_plate(trip["tractorPlate"]),
        "driver": trip["driverName"].strip(),
        "schedule_time": trip["loadTime"],
        "load_date": _format_date(trip["loadDate"]),
        "orders": orders,
    }


def _edit_changes(previous: Optional[dict], item: dict) -> dict:
    """O que mudou entre o último agendamento (foto "previous" do portal) e a viagem
    atual. Cada campo alterado vira (antes, depois); compartimentos por número, com
    (pedido, produto) ou None (vazio). Sem foto (agendamento anterior à migração 042
    do portal): "known" = False, e a edição refaz placa, motorista e compartimentos
    (data e horário não dá para saber - ficam como estão)."""
    current_compartments = {
        number: (order["number"], product)
        for order in item["orders"]
        for number, product in order["compartments"].items()
    }
    if not previous:
        return {
            "known": False,
            "scheduling_date": item["load_date"],
            "plate": (None, item["plate"]),
            "driver": (None, item["driver"]),
            "date": None,
            "time": None,
            "compartments": {number: (None, value) for number, value in current_compartments.items()},
            "added_orders": [],
            "removed_orders": [],
        }

    previous_compartments: Dict[str, tuple] = {
        str(c["number"]): (str(c.get("distributorOrderNumber") or "").strip(), c["productName"])
        for c in previous.get("compartments") or []
    }
    previous_plate = _normalize_plate(previous.get("tractorPlate") or "")
    previous_driver = (previous.get("driverName") or "").strip()
    previous_date = _format_date(previous["loadDate"]) if previous.get("loadDate") else item["load_date"]
    previous_time = previous.get("loadTime") or item["schedule_time"]
    previous_orders = {value[0] for value in previous_compartments.values()}
    current_orders = {value[0] for value in current_compartments.values()}

    def changed(old, new):
        return (old, new) if old != new else None

    return {
        "known": True,
        # O agendamento a alterar está na data ANTIGA na Gestão da Agenda.
        "scheduling_date": previous_date,
        "plate": changed(previous_plate, item["plate"]),
        # Sem acentos: trocar "JOAO" por "JOÃO" no cadastro não é troca de motorista.
        "driver": None if normalize_text(previous_driver) == normalize_text(item["driver"]) else (previous_driver, item["driver"]),
        "date": changed(previous_date, item["load_date"]),
        "time": changed(previous_time, item["schedule_time"]),
        "compartments": {
            number: (previous_compartments.get(number), current_compartments.get(number))
            for number in sorted(set(previous_compartments) | set(current_compartments), key=_compartment_sort_key)
            if previous_compartments.get(number) != current_compartments.get(number)
        },
        "added_orders": sorted(current_orders - previous_orders),
        "removed_orders": sorted(previous_orders - current_orders),
    }


def _compartment_sort_key(number: str):
    return (0, int(number)) if number.isdigit() else (1, number)


def _normalize_plate(plate: str) -> str:
    return plate.strip().upper().replace("-", "")


def _format_date(iso_date: str) -> str:
    return date.fromisoformat(iso_date).strftime("%d/%m/%Y")


def _load_from_json(schedules_path: str) -> List[dict]:
    try:
        with open(schedules_path, encoding="utf-8-sig") as file:
            raw_schedules = json.load(file)
    except (OSError, ValueError) as exc:
        raise RPAFrameworkException(f"Falha ao ler {schedules_path}: {exc}") from exc

    if not isinstance(raw_schedules, list):
        raise RPAFrameworkException(
            f"{schedules_path}: o conteúdo deve ser uma lista de programações (JSON array)."
        )

    items: List[dict] = []
    for index, raw in enumerate(raw_schedules, start=1):
        missing = [name for name in REQUIRED_JSON_FIELDS if not raw.get(name)]
        if missing:
            print(
                f"[AVISO] {schedules_path} programação {index}: campo(s) obrigatório(s) "
                f"ausente(s): {', '.join(missing)} - ignorada."
            )
            continue

        orders = []
        for order in raw["pedidos"]:
            if not order.get("numero") or not order.get("compartimentos"):
                print(
                    f"[AVISO] {schedules_path} programação {index}: pedido sem número ou "
                    f"compartimentos ({order}) - ignorado."
                )
                continue
            orders.append(
                {
                    "number": str(order["numero"]).strip(),
                    "compartments": {str(k).strip(): str(v).strip() for k, v in order["compartimentos"].items()},
                }
            )
        if not orders:
            print(f"[AVISO] {schedules_path} programação {index}: nenhum pedido válido - ignorada.")
            continue

        items.append(
            {
                "pickup_base": raw["base_retiro"].strip(),
                "plate": raw["placa"].strip().upper().replace("-", ""),
                "driver": raw["motorista"].strip(),
                "schedule_time": raw["horario"].strip(),
                "load_date": (raw.get("data_carregamento") or "").strip() or None,
                "orders": orders,
            }
        )

    print(f"[OK] {len(items)} programação(ões) carregada(s) de {schedules_path} (override PROGRAMACOES_PATH).")
    return items
