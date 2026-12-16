"""Cliente HTTP do Portal Bindi Log (integração RPA Ipiranga - agendamento).
Busca as viagens já planejadas e liberadas pelo Analista (conjunto, motorista,
horário do carregamento IPIRANGA e pedidos alocados), que o agente precisa
agendar no WAAgendamento, e devolve o resultado de cada agendamento. Falha de
conexão/autenticação é pré-requisito faltando - erro controlado."""

from typing import List, Optional

import requests

from Framework.RPAFrameworkException import RPAFrameworkException

REQUEST_TIMEOUT_SECONDS = 30


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def fetch_planned_trips(base_url: str, token: str, days_ahead: int) -> List[dict]:
    """GET /api/rpa/ipiranga/planejados - viagens liberadas com carregamento
    IPIRANGA cujos compartimentos ainda estão 'Programado', com data de carga
    entre hoje e hoje + days_ahead dias. Cada viagem traz tripId, loadDate,
    loadTime, tractorPlate, driverName e orders[] (orderId,
    distributorOrderNumber, items[] com productName e compartments[])."""
    url = f"{base_url.rstrip('/')}/api/rpa/ipiranga/planejados"
    try:
        response = requests.get(
            url, headers=_headers(token), params={"days": days_ahead}, timeout=REQUEST_TIMEOUT_SECONDS
        )
    except requests.RequestException as exc:
        raise RPAFrameworkException(f"Falha ao conectar no Portal Bindi Log ({url}): {exc}") from exc

    if response.status_code != 200:
        raise RPAFrameworkException(
            f"Portal Bindi Log recusou a busca de viagens planejadas (HTTP {response.status_code}): "
            f"{response.text[:300]}"
        )

    try:
        trips = response.json().get("trips", [])
    except ValueError as exc:
        raise RPAFrameworkException(f"Resposta inválida do Portal Bindi Log ({url}): {response.text[:300]}") from exc

    print(f"[OK] {len(trips)} viagem(ns) planejada(s) recebida(s) do Portal Bindi Log.")
    return trips


def report_scheduling(
    base_url: str,
    token: str,
    trip_id: int,
    scheduling_id: Optional[str],
    order_results: List[dict],
    scheduled_time: Optional[str] = None,
    item_errors: Optional[List[dict]] = None,
) -> dict:
    """POST /api/rpa/ipiranga/agendamentos - order_results é uma lista de
    {"orderId", "scheduled", "failed"?, "observation"?, "technicalDetail"?}. O
    portal grava o resultado só na viagem (o status do pedido não muda): agendado
    = cadastro da viagem com o ID do agendamento (selo REG); não agendado =
    observação em aberto na viagem; failed = erro em aberto na viagem (selo ERRO).
    scheduled_time ("HH:MM") = horário que a Ipiranga agendou (pode diferir do planejado);
    o portal mostra em "Carregamento na distribuidora". item_errors = [{"orderId",
    "orderItemId", "observation"}] dos produtos que ficaram de fora (ex.: sem saldo):
    erro só nos compartimentos desses itens.
    Levanta RuntimeError (erro do item, não da execução)."""
    url = f"{base_url.rstrip('/')}/api/rpa/ipiranga/agendamentos"
    payload = {
        "tripId": trip_id,
        "schedulingId": scheduling_id,
        "scheduledTime": scheduled_time or None,
        "orders": order_results,
        "itemErrors": item_errors or [],
    }
    try:
        response = requests.post(url, headers=_headers(token), json=payload, timeout=REQUEST_TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        raise RuntimeError(f"Falha ao conectar no Portal Bindi Log ({url}): {exc}") from exc

    if response.status_code != 200:
        raise RuntimeError(
            f"Portal Bindi Log recusou o resultado do agendamento da viagem {trip_id} "
            f"(HTTP {response.status_code}): {response.text[:300]}"
        )
    return response.json()


def fetch_edit_trips(base_url: str, token: str) -> List[dict]:
    """GET /api/rpa/ipiranga/edicoes - fila de edição: viagens já agendadas no
    WAAgendamento que o usuário reabriu, alterou e liberou de novo. Mesmo formato
    de /planejados, com isEdit, editRequestId, distributorReference (ID do
    agendamento a alterar) e previous (o que foi enviado no último agendamento:
    loadDate, loadTime, tractorPlate, driverName, compartments[]; nulo = sem foto)."""
    url = f"{base_url.rstrip('/')}/api/rpa/ipiranga/edicoes"
    try:
        response = requests.get(url, headers=_headers(token), timeout=REQUEST_TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        raise RPAFrameworkException(f"Falha ao conectar no Portal Bindi Log ({url}): {exc}") from exc

    if response.status_code != 200:
        raise RPAFrameworkException(
            f"Portal Bindi Log recusou a busca da fila de edição (HTTP {response.status_code}): "
            f"{response.text[:300]}"
        )

    try:
        trips = response.json().get("trips", [])
    except ValueError as exc:
        raise RPAFrameworkException(f"Resposta inválida do Portal Bindi Log ({url}): {response.text[:300]}") from exc

    print(f"[OK] {len(trips)} viagem(ns) na fila de edição do Portal Bindi Log.")
    return trips


def report_edit(
    base_url: str,
    token: str,
    edit_request_id: int,
    trip_id: int,
    edited: bool,
    observation: Optional[str] = None,
    technical_detail: Optional[str] = None,
    changes: Optional[str] = None,
    scheduling_id: Optional[str] = None,
    item_errors: Optional[List[dict]] = None,
    scheduled_time: Optional[str] = None,
) -> dict:
    """POST /api/rpa/ipiranga/edicoes - resultado da edição de um agendamento.
    edited=True: o portal fecha o pedido de edição, marca os pedidos Ipiranga da
    viagem como agendados (selo REG) e guarda a nova foto. edited=False:
    observation (obrigatória) vai para o usuário; a viagem só volta para a fila
    depois que ele corrigir e liberar de novo ou pedir "Tentar de novo".
    Levanta RuntimeError (erro do item, não da execução)."""
    url = f"{base_url.rstrip('/')}/api/rpa/ipiranga/edicoes"
    payload = {
        "editRequestId": edit_request_id,
        "tripId": trip_id,
        "edited": edited,
        "observation": observation or None,
        "technicalDetail": technical_detail or None,
        "changes": changes or None,
        "distributorReference": scheduling_id or None,
        "itemErrors": item_errors or [],
        # Horário "HH:MM" que a Ipiranga agendou (pode ser o mais próximo do planejado).
        "scheduledTime": scheduled_time or None,
    }
    try:
        response = requests.post(url, headers=_headers(token), json=payload, timeout=REQUEST_TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        raise RuntimeError(f"Falha ao conectar no Portal Bindi Log ({url}): {exc}") from exc

    if response.status_code != 200:
        raise RuntimeError(
            f"Portal Bindi Log recusou o resultado da edição {edit_request_id} da viagem {trip_id} "
            f"(HTTP {response.status_code}): {response.text[:300]}"
        )
    return response.json()


def report_processing(
    base_url: str,
    token: str,
    trip_id: int,
    processing: bool,
    action: str,
    step: Optional[str] = None,
    start: bool = False,
    timeout: int = REQUEST_TIMEOUT_SECONDS,
    progress: Optional[int] = None,
    deletion_request_id: Optional[int] = None,
) -> None:
    """POST /api/rpa/ipiranga/processando - liga (processing=True) ou desliga o selo
    PROCESSANDO da viagem no quadro (mesma animação da Vibra). action = 'register' ou
    'edit'; step = etapa atual, mostrada embaixo do selo; start=True marca o início da
    viagem (zera o tempo decorrido); progress = percentual 0-100 da barra.
    deletion_request_id = andamento de uma exclusão (a viagem já foi apagada no portal).
    Levanta RuntimeError; quem chama só avisa (o selo não pode parar o agendamento)."""
    url = f"{base_url.rstrip('/')}/api/rpa/ipiranga/processando"
    payload = {"tripId": trip_id, "processing": processing, "action": action, "start": start}
    if deletion_request_id is not None:
        payload["deletionRequestId"] = deletion_request_id
    if step:
        payload["step"] = step[:200]
    if progress is not None:
        payload["progress"] = progress
    try:
        response = requests.post(url, headers=_headers(token), json=payload, timeout=timeout)
    except requests.RequestException as exc:
        raise RuntimeError(f"Falha ao conectar no Portal Bindi Log ({url}): {exc}") from exc
    if response.status_code != 200:
        raise RuntimeError(
            f"Portal Bindi Log recusou o status de processamento da viagem {trip_id} "
            f"(HTTP {response.status_code}): {response.text[:300]}"
        )


def fetch_deletion_requests(base_url: str, token: str) -> List[dict]:
    """GET /api/rpa/ipiranga/exclusoes - fila de exclusão: quadros já agendados na
    Ipiranga que foram excluídos no portal. Cada um traz deletionRequestId, tripId,
    distributorReference (ID do agendamento), loadDate, tractorPlate e requestedBy."""
    url = f"{base_url.rstrip('/')}/api/rpa/ipiranga/exclusoes"
    try:
        response = requests.get(url, headers=_headers(token), timeout=REQUEST_TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        raise RPAFrameworkException(f"Falha ao conectar no Portal Bindi Log ({url}): {exc}") from exc
    if response.status_code != 200:
        raise RPAFrameworkException(
            f"Portal Bindi Log recusou a busca da fila de exclusão (HTTP {response.status_code}): {response.text[:300]}"
        )
    try:
        deletions = response.json().get("deletions", [])
    except ValueError as exc:
        raise RPAFrameworkException(f"Resposta inválida do Portal Bindi Log ({url}): {response.text[:300]}") from exc
    print(f"[OK] {len(deletions)} exclusão(ões) na fila do Portal Bindi Log.")
    return deletions


def report_deletion(
    base_url: str,
    token: str,
    deletion_request_id: int,
    deleted: bool,
    observation: Optional[str] = None,
    technical_detail: Optional[str] = None,
) -> dict:
    """POST /api/rpa/ipiranga/exclusoes - resultado da exclusão de um agendamento.
    deleted=True: excluído (ou já não estava na Ipiranga; observation opcional).
    deleted=False: observation (obrigatória) vai para o usuário.
    Levanta RuntimeError (erro do item, não da execução)."""
    url = f"{base_url.rstrip('/')}/api/rpa/ipiranga/exclusoes"
    payload = {
        "deletionRequestId": deletion_request_id,
        "deleted": deleted,
        "observation": observation or None,
        "technicalDetail": technical_detail or None,
    }
    try:
        response = requests.post(url, headers=_headers(token), json=payload, timeout=REQUEST_TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        raise RuntimeError(f"Falha ao conectar no Portal Bindi Log ({url}): {exc}") from exc
    if response.status_code != 200:
        raise RuntimeError(
            f"Portal Bindi Log recusou o resultado da exclusão {deletion_request_id} "
            f"(HTTP {response.status_code}): {response.text[:300]}"
        )
    return response.json()
