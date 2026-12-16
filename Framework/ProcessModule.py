"""PROCESS — login no Portal de Agendamento Ipiranga e, para cada programação
(viagem planejada no Portal Bindi Log), abre a alocação da Base de Retiro,
aplica os filtros, agenda os pedidos e devolve o resultado ao portal. Erro em
uma programação não interrompe as demais.

Depois dos agendamentos novos, na mesma sessão, vem a fila de edição (itens com
"is_edit"): viagem já agendada que o usuário reabriu, alterou e liberou de novo.
O agendamento existente é aberto em Gestão da Agenda > Editar Alocação e só o que
mudou é alterado; o resultado volta em POST /api/rpa/ipiranga/edicoes. Por último a
fila de exclusão ("is_deletion"): quadro já agendado que foi excluído no portal -
lixeira na Gestão da Agenda; resultado em POST /api/rpa/ipiranga/exclusoes."""

from typing import List, Optional

from Automation.IpirangaPortal import (
    SchedulingError,
    delete_scheduling,
    edit_scheduling,
    login,
    open_allocation,
    schedule_orders,
    set_step_reporter,
)
from Framework.InitModule import BotConfig
from Framework.RPAFrameworkException import RPAFrameworkException
from Log.LogModule import (
    STATUS_CONFIRMED_WITHOUT_ID,
    STATUS_DELETED,
    STATUS_EDITED,
    STATUS_ERROR,
    STATUS_NOT_SCHEDULED,
    STATUS_REPORT_FAILED,
    STATUS_SCHEDULED,
    STATUS_SIMULATED,
    LogModule,
)
from Utils.DriverFactory import create_driver, load_cookies, save_cookies
from Utils.PortalClient import report_deletion, report_edit, report_processing, report_scheduling

COOKIES_PATH = "ipiranga_cookies.json"
# Cada etapa enviada ao quadro do portal espera no máximo isto (a etapa é só informativa).
STEP_REQUEST_TIMEOUT_SECONDS = 10
TECHNICAL_ERROR_MESSAGE = (
    "Falha técnica do agente ao agendar no Portal Ipiranga. Agende manualmente se for urgente e acione o "
    "suporte da automação."
)
TECHNICAL_EDIT_ERROR_MESSAGE = (
    "Falha técnica do agente ao editar o agendamento {scheduling_id} no Portal Ipiranga. Faça a alteração "
    "manualmente se for urgente e acione o suporte da automação."
)
TECHNICAL_DELETION_ERROR_MESSAGE = (
    "Falha técnica do agente ao excluir o agendamento {scheduling_id} no Portal Ipiranga. Exclua manualmente "
    "na Ipiranga se for urgente e acione o suporte da automação."
)


def process_items(items: List[dict], config: BotConfig, log_module: LogModule) -> None:

    if not items:
        print("[INFO] Nenhuma programação a agendar na Ipiranga - não abrindo o navegador.")
        return

    driver = create_driver(
        headless=config.headless,
        user_data_dir=config.chrome_user_data_dir,
        profile_directory=config.chrome_profile_directory,
        user_agent=config.chrome_user_agent,
        window_size=config.chrome_window_size,
        chrome_binary_path=config.chrome_binary_path,
    )

    # Agendamentos novos primeiro, depois as edições e por último as exclusões.
    items = sorted(items, key=lambda item: 2 if item.get("is_deletion") else 1 if item.get("is_edit") else 0)
    logged_in = False
    # O login vale para a sessão inteira; no quadro ele aparece como etapa da 1ª viagem.
    first_trip = items[0] if _shows_processing(items[0]) else None
    if first_trip:
        _set_processing(config, first_trip, True)
    try:
        load_cookies(driver, COOKIES_PATH)
        try:
            home_url = login(driver, config.username, config.password)
        except Exception as exc:
            if first_trip:
                _set_processing(config, first_trip, False)
            screenshot_path = _save_screenshot(driver, "erro_login.png")
            raise RPAFrameworkException(f"Falha no login do WAAgendamento: {exc} (screenshot: {screenshot_path})") from exc
        logged_in = True
        save_cookies(driver, COOKIES_PATH)

        for index, item in enumerate(items, start=1):
            print("=" * 55)
            if item is not first_trip:
                _set_processing(config, item, True)
            try:
                if item.get("is_deletion"):
                    _process_deletion(driver, home_url, config, item, index, len(items), log_module)
                elif item.get("is_edit"):
                    _process_edit(driver, home_url, config, item, index, len(items), log_module)
                else:
                    _process_schedule(driver, home_url, config, item, index, len(items), log_module)
            finally:
                # O resultado (agendamentos/edicoes) já limpa a marca; isto cobre o caso
                # sem resultado no portal (retorno falhou, item sem viagem).
                _set_processing(config, item, False)

    finally:
        set_step_reporter(None)
        # Só com login confirmado: cookies de uma tentativa falha sobrescreveriam uma sessão boa.
        if logged_in:
            save_cookies(driver, COOKIES_PATH)
        try:
            driver.quit()
        except Exception as exc:  # noqa: BLE001 - falha ao encerrar não pode mascarar um erro anterior
            print(f"[AVISO] Falha ao encerrar o Chrome ao final da execução (ignorado): {exc}")


def _process_schedule(driver, home_url: str, config: BotConfig, item: dict, index: int, total: int, log_module: LogModule) -> None:
    trip_label = f"viagem {item['trip_id']} | " if item.get("trip_id") else ""
    print(
        f"[INFO] Programação {index}/{total}: {trip_label}base {item['pickup_base']} | "
        f"placa {item['plate']} | motorista {item['driver']} | {item['load_date'] or 'hoje'} "
        f"{item['schedule_time']}"
    )
    for order in item["orders"]:
        compartments = ", ".join(f"{number}: {product}" for number, product in order["compartments"].items())
        print(f"[INFO]   Pedido {order['number']} | {compartments}")
    try:
        open_allocation(driver, home_url, item["pickup_base"])
        result = schedule_orders(driver, item)
    except Exception as exc:  # noqa: BLE001 - erro por programação não pode parar o loop
        screenshot_path = _save_screenshot(driver, f"erro_agendamento_{index}.png")
        user_message = exc.user_message if isinstance(exc, SchedulingError) else TECHNICAL_ERROR_MESSAGE
        print(f"[ERRO] Falha na programação da placa {item['plate']}: {user_message}")
        print(f"[INFO]   Detalhe técnico: {exc} (screenshot: {screenshot_path})")
        technical_detail = f"{exc} (screenshot: {screenshot_path})"
        detail = f"{user_message} | Detalhe técnico: {technical_detail}"
        if item.get("trip_id"):
            try:
                _report_error_to_portal(config, item, user_message, technical_detail)
            except Exception as report_exc:  # noqa: BLE001 - registra no CSV e segue
                print(f"[ERRO] Falha ao informar o erro da placa {item['plate']} ao Portal Bindi Log: {report_exc}")
                detail = f"{detail} | Retorno ao portal falhou: {report_exc}"
        log_module.write_result(item, STATUS_ERROR, detail=detail)
        return

    if item.get("dry_run"):
        status = STATUS_SIMULATED
        print(f"[OK] Simulação da placa {item['plate']} percorreu os passos 1-8 sem erro.")
    elif not result["scheduled_orders"]:
        status = STATUS_NOT_SCHEDULED
        print(f"[AVISO] Nenhum pedido da placa {item['plate']} pôde ser programado.")
    elif result["scheduling_id"]:
        status = STATUS_SCHEDULED
        print(f"[OK] Placa {item['plate']} agendada - ID {result['scheduling_id']}.")
    else:
        status = STATUS_CONFIRMED_WITHOUT_ID
        print(f"[AVISO] Placa {item['plate']} confirmada, mas o ID do agendamento não foi capturado.")

    observations = {**result["order_notes"], **result["skipped_orders"]}
    detail = " | ".join(f"Pedido {number}: {text}" for number, text in observations.items())
    skipped_text = _skipped_items_text(result.get("skipped_items"))
    if skipped_text:
        detail = f"{detail} | {skipped_text}" if detail else skipped_text
    if result.get("scheduled_time") and result["scheduled_time"] != item["schedule_time"]:
        time_note = f"Agendado às {result['scheduled_time']} (planejado {item['schedule_time']})"
        detail = f"{time_note} | {detail}" if detail else time_note
    if item.get("trip_id"):
        try:
            _report_to_portal(config, item, result)
        except Exception as exc:  # noqa: BLE001 - o agendamento já foi feito; registra e segue
            # Não reverte o status: na Ipiranga o agendamento existe. Precisa de ajuste manual no portal.
            print(f"[ERRO] Placa {item['plate']} agendada, mas o retorno ao Portal Bindi Log falhou: {exc}")
            detail = f"{status} - retorno ao portal falhou: {exc}" + (f" | {detail}" if detail else "")
            status = STATUS_REPORT_FAILED

    log_module.write_result(
        item,
        status,
        scheduled_orders=result["scheduled_orders"],
        scheduling_id=result["scheduling_id"] or "",
        detail=detail,
    )

def _process_deletion(
    driver, home_url: str, config: BotConfig, item: dict, index: int, total: int, log_module: LogModule
) -> None:
    deletion_label = f"Exclusão {item['deletion_request_id']}"
    scheduling_label = item.get("scheduling_id") or "(sem ID)"
    print(
        f"[INFO] {deletion_label} {index}/{total}: viagem {item.get('trip_id')} | agendamento {scheduling_label} | "
        f"placa {item['plate'] or '-'} | {item['load_date']} | excluído por {item.get('requested_by') or '-'}"
    )
    try:
        result = delete_scheduling(driver, home_url, item)
    except Exception as exc:  # noqa: BLE001 - erro por exclusão não pode parar o loop
        screenshot_path = _save_screenshot(driver, f"erro_exclusao_{index}.png")
        user_message = (
            exc.user_message if isinstance(exc, SchedulingError)
            else TECHNICAL_DELETION_ERROR_MESSAGE.format(scheduling_id=scheduling_label)
        )
        technical_detail = f"{exc} (screenshot: {screenshot_path})"
        print(f"[ERRO] Falha na exclusão do agendamento {scheduling_label}: {user_message}")
        print(f"[INFO]   Detalhe técnico: {technical_detail}")
        detail = f"{deletion_label} | {user_message} | Detalhe técnico: {technical_detail}"
        try:
            report_deletion(
                config.portal_api_url, config.portal_api_token, item["deletion_request_id"], False,
                observation=user_message, technical_detail=technical_detail[:1000],
            )
            print(f"[OK] Erro da exclusão {item['deletion_request_id']} informado ao Portal Bindi Log.")
        except Exception as report_exc:  # noqa: BLE001 - registra no CSV e segue
            print(f"[ERRO] Falha ao informar o erro da exclusão {item['deletion_request_id']} ao Portal Bindi Log: {report_exc}")
            detail = f"{detail} | Retorno ao portal falhou: {report_exc}"
        log_module.write_result(item, STATUS_ERROR, scheduling_id=item.get("scheduling_id") or "", detail=detail)
        return

    detail = f"{deletion_label} | {result['note'] or 'Agendamento excluído na Ipiranga'}"
    if item.get("dry_run"):
        log_module.write_result(item, STATUS_SIMULATED, scheduling_id=item.get("scheduling_id") or "", detail=detail)
        return
    status = STATUS_DELETED
    try:
        report_deletion(
            config.portal_api_url, config.portal_api_token, item["deletion_request_id"], True,
            observation=result["note"] or None,
        )
        print(f"[OK] Resultado da exclusão {item['deletion_request_id']} enviado ao Portal Bindi Log.")
    except Exception as exc:  # noqa: BLE001 - já excluído na Ipiranga; a exclusão volta no próximo ciclo e só confere
        print(f"[ERRO] Agendamento {scheduling_label} excluído na Ipiranga, mas o retorno ao Portal Bindi Log falhou: {exc}")
        detail = f"{detail} | Retorno ao portal falhou: {exc}"
        status = STATUS_REPORT_FAILED
    log_module.write_result(item, status, scheduling_id=item.get("scheduling_id") or "", detail=detail)


def _process_edit(driver, home_url: str, config: BotConfig, item: dict, index: int, total: int, log_module: LogModule) -> None:
    edit_label = f"Edição {item['edit_request_id']}"
    scheduling_label = item.get("scheduling_id") or "(sem ID)"
    print(
        f"[INFO] {edit_label} {index}/{total}: viagem {item['trip_id']} | agendamento {scheduling_label} | "
        f"placa {item['plate']} | motorista {item['driver']} | {item['load_date']} {item['schedule_time']}"
    )
    if not item["changes"]["known"]:
        print("[AVISO] Portal sem a foto do último agendamento (anterior à migração 042): refazendo veículo, motorista e compartimentos.")
    try:
        result = edit_scheduling(driver, home_url, item)
    except Exception as exc:  # noqa: BLE001 - erro por edição não pode parar o loop
        screenshot_path = _save_screenshot(driver, f"erro_edicao_{index}.png")
        user_message = (
            exc.user_message if isinstance(exc, SchedulingError)
            else TECHNICAL_EDIT_ERROR_MESSAGE.format(scheduling_id=scheduling_label)
        )
        technical_detail = f"{exc} (screenshot: {screenshot_path})"
        print(f"[ERRO] Falha na edição do agendamento {scheduling_label}: {user_message}")
        print(f"[INFO]   Detalhe técnico: {technical_detail}")
        detail = f"{edit_label} | {user_message} | Detalhe técnico: {technical_detail}"
        try:
            report_edit(
                config.portal_api_url, config.portal_api_token, item["edit_request_id"], item["trip_id"], False,
                observation=user_message, technical_detail=technical_detail[:1000],
            )
            print(f"[OK] Erro da edição {item['edit_request_id']} informado ao Portal Bindi Log.")
        except Exception as report_exc:  # noqa: BLE001 - registra no CSV e segue
            print(f"[ERRO] Falha ao informar o erro da edição {item['edit_request_id']} ao Portal Bindi Log: {report_exc}")
            detail = f"{detail} | Retorno ao portal falhou: {report_exc}"
        log_module.write_result(item, STATUS_ERROR, scheduling_id=item.get("scheduling_id") or "", detail=detail)
        return

    notes = [f"Pedido {number}: {text}" for number, text in (result.get("order_notes") or {}).items()]
    if result.get("scheduled_time") and result["scheduled_time"] != item["schedule_time"]:
        notes.append(f"Agendado às {result['scheduled_time']} (planejado {item['schedule_time']})")
    changes_text = "; ".join(result["changes"] + notes) or "nada que a Ipiranga recebe mudou - agendamento mantido"
    detail = f"{edit_label} | {changes_text}"
    if item.get("dry_run"):
        print(f"[OK] Simulação da edição do agendamento {scheduling_label} sem erro: {changes_text}.")
        log_module.write_result(item, STATUS_SIMULATED, scheduling_id=result["scheduling_id"] or "", detail=detail)
        return

    status = STATUS_EDITED
    print(f"[OK] Agendamento {scheduling_label} editado na Ipiranga: {changes_text}.")
    try:
        report_edit(
            config.portal_api_url, config.portal_api_token, item["edit_request_id"], item["trip_id"], True,
            changes=changes_text, scheduling_id=result["scheduling_id"],
            item_errors=_item_errors(item, result.get("skipped_items")),
            scheduled_time=result.get("scheduled_time"),
        )
        print(f"[OK] Resultado da edição {item['edit_request_id']} enviado ao Portal Bindi Log.")
    except Exception as exc:  # noqa: BLE001 - já está na Ipiranga; a edição volta no próximo ciclo e só confere
        print(f"[ERRO] Agendamento {scheduling_label} editado na Ipiranga, mas o retorno ao Portal Bindi Log falhou: {exc}")
        detail = f"{detail} | Retorno ao portal falhou: {exc}"
        status = STATUS_REPORT_FAILED
    log_module.write_result(item, status, scheduling_id=result["scheduling_id"] or "", detail=detail)


def _report_to_portal(config: BotConfig, item: dict, result: dict) -> None:
    order_results = []
    for order in item["orders"]:
        if order["number"] in result["scheduled_orders"]:
            order_result = {"orderId": order["order_id"], "scheduled": True}
            if order["number"] in result["order_notes"]:
                order_result["observation"] = result["order_notes"][order["number"]]
            order_results.append(order_result)
        else:
            observation = result["skipped_orders"].get(order["number"], "Não programado pelo agente.")
            order_results.append({"orderId": order["order_id"], "scheduled": False, "observation": observation})

    response = report_scheduling(
        config.portal_api_url, config.portal_api_token, item["trip_id"], result["scheduling_id"], order_results,
        result.get("scheduled_time"), _item_errors(item, result.get("skipped_items")),
    )
    print(
        f"[OK] Resultado enviado ao Portal Bindi Log: {response.get('registered', 0)} pedido(s) registrado(s), "
        f"{response.get('alreadyRegistered', 0)} já registrado(s), {response.get('notes', 0)} observação(ões)."
    )


def _item_errors(item: dict, skipped_items) -> List[dict]:
    """Um erro por compartimento que ficou de fora: o portal marca ERRO só nele (o
    mesmo item do pedido pode estar em outros compartimentos que carregaram)."""
    orders_by_number = {order["number"]: order for order in item["orders"]}
    errors: List[dict] = []
    for skipped in skipped_items or []:
        order = orders_by_number.get(skipped["order_number"])
        item_id = (order or {}).get("item_ids", {}).get(skipped["compartment"])
        if not order or item_id is None:
            continue
        compartment = str(skipped["compartment"])
        errors.append(
            {
                "orderId": order["order_id"],
                "orderItemId": item_id,
                "compartmentNumber": int(compartment) if compartment.isdigit() else None,
                "observation": (
                    f"Compartimento C{compartment} não preenchido: o produto {skipped['product']} do pedido "
                    f"{skipped['order_number']} ficou sem saldo na Ipiranga ({skipped['message']}). "
                    "O restante da viagem foi agendado."
                ),
            }
        )
    return errors


def _skipped_items_text(skipped_items) -> str:
    return " | ".join(
        f"Comp-{s['compartment']}: {s['product']} (pedido {s['order_number']}) sem saldo - não carregado"
        for s in skipped_items or []
    )


def _report_error_to_portal(config: BotConfig, item: dict, user_message: str, technical_detail: str) -> None:
    """Erro em aberto na viagem (selo ERRO no quadro de viagens, com 'Detalhes
    técnicos'); o status do pedido não muda. A viagem só volta no planejados
    depois que o usuário alterar e liberar de novo ou clicar 'Tentar de novo'."""
    order_results = [
        {
            "orderId": order["order_id"],
            "scheduled": False,
            "failed": True,
            "observation": user_message,
            "technicalDetail": technical_detail[:1000],
        }
        for order in item["orders"]
    ]
    response = report_scheduling(config.portal_api_url, config.portal_api_token, item["trip_id"], None, order_results)
    print(
        f"[OK] Erro informado ao Portal Bindi Log: erro na viagem {item['trip_id']} ({response.get('failed', 0)} pedido(s)), "
        f"{response.get('notes', 0)} observação(ões)."
    )


def _shows_processing(item: dict) -> bool:
    # Sem viagem (programação simulada ou PROGRAMACOES_PATH) não há quadro no portal.
    return bool(item.get("trip_id")) or bool(item.get("deletion_request_id"))


def _set_processing(config: BotConfig, item: dict, processing: bool) -> None:
    """Selo PROCESSANDO da viagem no quadro do portal (mesma animação da Vibra) e,
    enquanto ligado, a etapa atual e o percentual (report_step do IpirangaPortal).
    Falha só avisa: o selo não pode impedir o agendamento."""
    set_step_reporter(None)
    if not _shows_processing(item):
        return
    if item.get("is_deletion"):
        action, first_step = "delete", "Iniciando a exclusão do agendamento"
    elif item.get("is_edit"):
        action, first_step = "edit", "Iniciando a alteração do agendamento"
    else:
        action, first_step = "register", "Iniciando o agendamento"
    try:
        report_processing(
            config.portal_api_url, config.portal_api_token, item.get("trip_id"), processing, action,
            step=first_step if processing else None, start=processing, progress=0 if processing else None,
            deletion_request_id=item.get("deletion_request_id"),
        )
    except Exception as exc:  # noqa: BLE001 - só o selo do quadro
        state = "processando" if processing else "fim do processamento"
        print(f"[AVISO] Não foi possível marcar a viagem {item.get('trip_id')} como {state} no portal: {exc}")
        return
    if processing:
        set_step_reporter(_step_sender(config, item, action))


def _step_sender(config: BotConfig, item: dict, action: str):
    """Envia cada etapa ao portal. Depois de uma falha para de enviar nesta viagem
    (portal fora do ar não pode somar um timeout a cada etapa). O percentual nunca recua
    (a seleção dos compartimentos pode recomeçar)."""
    state = {"enabled": True, "progress": 0}

    def send(text: str, progress: Optional[int] = None) -> None:
        if not state["enabled"]:
            return
        if progress is not None:
            state["progress"] = max(state["progress"], min(int(progress), 100))
        try:
            report_processing(
                config.portal_api_url, config.portal_api_token, item.get("trip_id"), True, action,
                step=text, progress=state["progress"], timeout=STEP_REQUEST_TIMEOUT_SECONDS,
                deletion_request_id=item.get("deletion_request_id"),
            )
        except Exception:
            state["enabled"] = False
            raise

    return send


def _save_screenshot(driver, path: str) -> str:
    try:
        driver.save_screenshot(path)
        return path
    except Exception as exc:  # noqa: BLE001 - screenshot é diagnóstico, não pode mascarar o erro original
        print(f"[AVISO] Falha ao salvar screenshot {path}: {exc}")
        return "-"
