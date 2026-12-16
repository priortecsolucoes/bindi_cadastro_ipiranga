"""Passos de automação do Portal de Agendamento Ipiranga (WAAgendamento) via Selenium:
login e alocação de pedidos (agendamento) por veículo/motorista.

Fluxo (ER, tópico 11 "Fluxo Cadastro de Transporte - Distribuidora Ipiranga"):
Login > 1 Tela Principal (ícone de ficha na linha da Base de Betim) > 2 Tela de
pedidos ("Alocar Pedido") > 3 Filtros (FOB, Apenas Liberados, data de carga -5 .. data de carga;
sem o pedido, data de carga .. +5) +
Lupa > 4 Marca os pedidos do mesmo motorista/caminhão + "Alocar Pedido" >
5 Data Saída + Placa + lupa da placa > 6 Motorista > 7 Horário > 8 Para cada
pedido, rádio da linha 'Registrado' (se só houver 'Em Análise', usa essa e
registra observação) + produto <-> compartimento; saldo insuficiente registra
observação > 9 Confirmar (popup de compartimento vazio -> "Sim") > salva o ID do
agendamento.

Edição (fila de edição do portal, edit_scheduling): Gestão da Agenda > ícone de
lista da Base de Retiro > data do agendamento > marca o agendamento pelo ID >
Editar Agendamento > Editar Alocação > altera só o que mudou na viagem (veículo e
compartimentos, motorista, produto de um compartimento) > Confirmar. Seletores
vindos de automacao_agendamento.py.

Seletores do login e da tela Alocar Pedido (filtros + grade #grid-pedidos)
confirmados via DOM real no projeto Bind-Rpa (monitoramento Ipiranga). Os
demais (Filiais e telas dos passos 4 em diante) ainda não foram confirmados
via DOM real - estão nas constantes abaixo para ajuste.
"""

import re
import time
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from selenium import webdriver
from selenium.common.exceptions import InvalidElementStateException, NoSuchElementException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

from Utils.TextUtils import normalize_text

BASE_URL = "https://sites2.ipiranga.com.br/WAAgendamento"
LOGIN_URL = f"{BASE_URL}/usuario/login"

DEFAULT_TIMEOUT = 30
# Janelas de busca dos pedidos (Data Inicial .. Data Final do filtro): primeiro
# FILTER_DAYS dias antes da data de carga até ela; se faltar pedido, da data de
# carga até FILTER_DAYS dias depois. A Ipiranga recusa intervalo maior que 5 dias contando
# o primeiro e o último ("O intervalo entre a Data de Início e a Data de Fim do pedido não pode
# ultrapassar 5 dias"): 4 dias de diferença = 5 dias no filtro.
FILTER_DAYS = 4
# Depois da lupa, quanto esperar a linha do pedido aparecer ao pesquisar na grade.
ORDER_ROW_TIMEOUT = 8
# Depois de escolher o produto de um compartimento, espera a Ipiranga validar o saldo.
COMPARTMENT_SETTLE_SECONDS = 1.5

# Tela Filiais (colunas: ícone, Nome, Código, Núcleo). Compara só Nome e Código -
# o mesmo nome aparece na coluna Núcleo de outras filiais.
FILIAIS_TITLE_XPATH = "//*[normalize-space(text())='Filiais']"
BASE_ROW_XPATH = "//tr[normalize-space(td[2])='{base}' or normalize-space(td[3])='{base}']"
ROW_ICON_XPATH = "./td[1]//*[self::a or self::button or self::i or self::span or self::img]"
# Menu superior (confirmado via DOM): <div id="apps-menu"> ... <a href="/WAAgendamento/alocacaoPedido/consultar">.
# Sem a classe 'menucolor': ela é adicionada depois por JS do portal e nem sempre está lá.
ALLOCATE_ORDER_MENU_SELECTOR = "#apps-menu a[href*='alocacaoPedido/consultar']"

# Campo "Pesquisar" acima da grade (confirmado via DOM): filtra a grade enquanto se digita
# (ng-change="vm.pesquisar()"). Só existe depois da lupa, quando a pesquisa trouxe pedidos.
GRID_SEARCH_SELECTOR = "input[type='search'][ng-model='vm.busca']"
# Grade #grid-pedidos (confirmada): [checkbox, Filial, Pedido, Item, ...]
ORDER_CHECKBOXES_XPATH = "//table[@id='grid-pedidos']//tbody/tr[normalize-space(td[3])='{number}']//input[@type='checkbox']"
# Botão do formulário, não o link do menu superior com o mesmo texto.
ALLOCATE_ORDER_BUTTON_XPATH = (
    "//*[self::button or self::input or self::a][contains(normalize-space(.), 'Alocar Pedido') or @value='Alocar Pedido']"
    "[not(contains(@href,'alocacaoPedido'))][not(ancestor::*[@id='apps-menu-wrapper' or @id='apps-menu'])]"
)

DEPARTURE_DATE_XPATH = "//label[contains(., 'Data Sa')]/following::input[1]"
PLATE_INPUT_XPATH = "//label[contains(., 'Placa')]/following::input[1]"
PLATE_SEARCH_XPATH = "//label[contains(., 'Placa')]/following::*[contains(@class,'search') or contains(@class,'lupa') or contains(@title,'Pesquisar')][1]"
DRIVER_SELECT_XPATH = "//label[contains(., 'Motorista')]/following::select[1]"
SCHEDULE_TIME_SELECT_XPATH = "//label[contains(., 'Hor')]/following::select[1]"
# Combo Horários (confirmado via DOM): <select id="horarios" ng-model="vm.horario">, opções
# "HH:MM - HH:MM"; fica desabilitado até a grade de horários carregar.
SCHEDULE_TIME_SELECT_ID = "horarios"
# Horário planejado indisponível: aceita o livre mais próximo até esta diferença (mesma regra da Vibra).
MAX_SCHEDULE_TIME_DIFF_MINUTES = 60
# Grade "Pedidos Selecionados" (confirmada via DOM): <div id="grid-itens-selecionados">, colunas
# td[nome-coluna="numero"] e td[nome-coluna="saldo"] (saldo do pedido em litros).
ORDER_BALANCE_XPATH = (
    "//div[@id='grid-itens-selecionados']//tbody/tr[td[@nome-coluna='numero'][normalize-space()='{number}']]"
    "/td[@nome-coluna='saldo']"
)
NUMBER_PATTERN = re.compile(r"\d[\d.]*(?:,\d+)?")
TIME_PATTERN = re.compile(r"\b([01]\d|2[0-3]):[0-5]\d\b")

# Tabela "Pedidos Selecionados": rádio na linha do pedido.
ORDER_RADIO_XPATH = "//tr[td[normalize-space(.)='{number}']]//input[@type='radio']"
# Seção "Compartimentos" (confirmada via DOM): um card por compartimento
# (div[ng-repeat="compartimento in vm.alocacao.compartimentos"]) com rodapé
# "Comp-N: capacidade" e o combo Produto (select[ng-model="compartimento.grupoProduto"]).
# Opções: "ORIGINAL ETANOL - Registrado", value "61975:10000300:Registrado:000000"
# (pedido:código do produto:situação:...) - é aqui que aparece Registrado x Em Análise.
COMPARTMENT_SELECT_XPATH = (
    "//div[@ng-repeat='compartimento in vm.alocacao.compartimentos']"
    "[.//*[contains(normalize-space(text()), 'Comp-{compartment}:')]]"
    "//select[@ng-model='compartimento.grupoProduto']"
)
ERROR_MESSAGE_XPATH = (
    "//*[contains(@class,'alert-danger') or contains(@class,'msg-error') or contains(@class,'toast-error')]"
    "[not(ancestor-or-self::*[@id='msg-erro'])]"
)

# "x" da mensagem de erro (ex.: "Produto não possui mais saldo disponível"); a mensagem fica
# dentro de <ipp-mensagem>, o "x" pode estar nela ou no container.
ERROR_CLOSE_XPATH = (
    "./ancestor-or-self::*[self::ipp-mensagem or contains(@class,'msg-error') or contains(@class,'alert')][1]"
    "//*[contains(@class,'close') or contains(@class,'ico-close') or contains(@ng-click,'fechar') "
    "or contains(@ng-click,'remover') or contains(@ng-click,'limpar') or normalize-space(text())='×']"
)

# Botão Confirmar da alocação (confirmado via DOM): <a class="btn btn-prime" ng-click="vm.confirmar()">.
CONFIRM_BUTTON_SELECTOR = "a.btn-prime[ng-click='vm.confirmar()']"
YES_BUTTON_XPATH = "//*[self::button or self::a][normalize-space(.)='Sim']"

# Retorno da lupa da Placa (confirmados via DOM):
# - erro na página (ex.: "Veículo não cadastrado..."): <ipp-mensagem id="msg-alocacao-pedido"> > div.msg-error
# - modal "Alerta" (ex.: Cert. de Registro e Lic. vencidos) com botão Confirmar
PAGE_ERROR_SELECTOR = "#msg-alocacao-pedido div.msg-error"
ALERT_MODAL_SELECTOR = "#modal-mensagem .modal-window"
ALERT_MODAL_BODY_SELECTOR = "#modal-mensagem .modal-body-wrapper"
ALERT_MODAL_CONFIRM_SELECTOR = "#modal-mensagem a.btn-prime.ico-ok-option"
PLATE_SEARCH_RESULT_TIMEOUT = 5
SCHEDULING_ID_XPATH = "//*[contains(., 'Agendamento') and (contains(., 'nº') or contains(., 'ID') or contains(., 'número'))]"

LOADING_TEXT_XPATH = "//*[contains(text(),'Aguarde alguns instantes')]"

# Percentual aproximado da viagem (0-100) para a barra do selo PROCESSANDO no quadro
# do portal; agendamento e edição usam a mesma escala.
PROGRESS_LOGIN_START = 2
PROGRESS_LOGGED_IN = 10
PROGRESS_BASE = 15
PROGRESS_MENU = 20
PROGRESS_FILTER = 25
PROGRESS_ORDERS = 35
PROGRESS_PLATE = 45
PROGRESS_DRIVER = 55
PROGRESS_TIME = 60
PROGRESS_LOAD_START = 65
PROGRESS_LOAD_END = 85
PROGRESS_CONFIRM = 90
PROGRESS_JUSTIFICATION = 95

# Etapa atual mostrada no quadro de viagens do portal (selo PROCESSANDO). O ProcessModule
# liga o reporter para a viagem em andamento; sem reporter, report_step não faz nada.
_step_reporter = None


def set_step_reporter(callback) -> None:
    global _step_reporter
    _step_reporter = callback


def report_step(text: str, progress: Optional[int] = None) -> None:
    if _step_reporter is None:
        return
    try:
        _step_reporter(text, progress)
    except Exception as exc:  # noqa: BLE001 - a etapa é só informativa, não pode parar o agendamento
        print(f"[AVISO] Falha ao enviar a etapa '{text}' ao portal: {exc}")


# --------------------------------------------------------------------------
# Login
# --------------------------------------------------------------------------
class SchedulingError(RuntimeError):
    """Erro de negócio no agendamento (motorista não cadastrado, horário
    indisponível...): user_message vai para o Portal Bindi Log, para o Analista
    tratar; a mensagem completa (str) mantém o detalhe técnico para o log."""

    def __init__(self, user_message: str, technical_detail: str = ""):
        super().__init__(f"{user_message} ({technical_detail})" if technical_detail else user_message)
        self.user_message = user_message


def login(driver: webdriver.Chrome, username: str, password: str, timeout: int = DEFAULT_TIMEOUT) -> str:
    """Abre o portal e, se a sessão do perfil do bot não estiver mais válida,
    autentica. Devolve a URL da tela principal (home), ponto de partida de
    cada programação. Logado = tela Filiais ou menu superior visível (com
    sessão reaproveitada o portal pode abrir /home/index só com o menu)."""
    print("[INFO] Acessando o Portal de Agendamento Ipiranga...")
    report_step("Acessando o Portal de Agendamento Ipiranga", PROGRESS_LOGIN_START)
    driver.get(BASE_URL)

    try:
        WebDriverWait(driver, timeout).until(lambda d: _is_logged_in(d) or d.find_elements(By.ID, "codigoUsuario"))
    except TimeoutException as exc:
        raise RuntimeError(
            f"Nem a tela de login nem a tela principal apareceram a tempo. {_page_diagnosis(driver)}"
        ) from exc

    if _is_logged_in(driver):
        print("[OK] Sessão reaproveitada do perfil do bot - login não foi necessário.")
        report_step("Login feito (sessão reaproveitada)", PROGRESS_LOGGED_IN)
        return driver.current_url

    username_field = driver.find_element(By.ID, "codigoUsuario")
    username_field.clear()
    username_field.send_keys(username)
    password_field = driver.find_element(By.ID, "senha")
    password_field.clear()
    password_field.send_keys(password)
    driver.find_element(By.CSS_SELECTOR, "input[type='submit'].btn-prime").click()

    try:
        WebDriverWait(driver, timeout).until(_is_logged_in)
    except TimeoutException as exc:
        raise RuntimeError(
            f"Login não confirmado: a tela principal não carregou. Verifique usuário/senha. {_page_diagnosis(driver)}"
        ) from exc

    print("[OK] Login realizado com sucesso.")
    report_step("Login feito", PROGRESS_LOGGED_IN)
    return driver.current_url


def _is_logged_in(driver: webdriver.Chrome) -> bool:
    return bool(
        driver.find_elements(By.XPATH, FILIAIS_TITLE_XPATH)
        or driver.find_elements(By.CSS_SELECTOR, ALLOCATE_ORDER_MENU_SELECTOR)
    )


def _page_diagnosis(driver: webdriver.Chrome) -> str:
    """URL atual + avisos visíveis, para o erro dizer o motivo (credencial
    recusada, bloqueio da Akamai...). Ignora o 'Browser incompatível'
    (#msg-erro), que só some quando o CSS do portal carrega."""
    try:
        if "access denied" in (driver.title or "").lower():
            return f"Bloqueado pela Akamai (Access Denied). URL atual: {driver.current_url}"
        messages = [
            element.text.strip()
            for element in driver.find_elements(By.CSS_SELECTOR, ".msg-error, .js-msg-area, .alert")
            if element.is_displayed() and element.text.strip()
            and not element.find_elements(By.XPATH, "ancestor-or-self::*[@id='msg-erro']")
        ]
        detail = f"Mensagem do portal: {' | '.join(dict.fromkeys(messages))}. " if messages else ""
        return f"{detail}URL atual: {driver.current_url}"
    except Exception as exc:  # noqa: BLE001 - diagnóstico não pode mascarar o erro original
        return f"URL atual: {driver.current_url} (diagnóstico falhou: {exc})"


# --------------------------------------------------------------------------
# Passos 1-3: tela principal > Alocar Pedido > filtros
# --------------------------------------------------------------------------
def open_allocation(driver: webdriver.Chrome, home_url: str, pickup_base: str, timeout: int = DEFAULT_TIMEOUT) -> None:
    """Parte sempre da tela principal: ícone de ficha da Base de Retiro (se a
    tela Filiais estiver aberta) > menu Alocar Pedido."""
    driver.get(home_url)
    try:
        WebDriverWait(driver, timeout).until(_is_logged_in)
    except TimeoutException as exc:
        raise RuntimeError(f"Tela principal do portal não carregou. {_page_diagnosis(driver)}") from exc

    if driver.find_elements(By.XPATH, FILIAIS_TITLE_XPATH):
        print(f"[INFO] 1. Tela principal > ficha da base {pickup_base}")
        report_step(f"Abrindo a base {pickup_base}", PROGRESS_BASE)
        try:
            row = WebDriverWait(driver, timeout).until(
                EC.presence_of_element_located((By.XPATH, BASE_ROW_XPATH.format(base=pickup_base)))
            )
        except TimeoutException as exc:
            raise SchedulingError(
                f"Base de retiro '{pickup_base}' não encontrada no Portal Ipiranga.", _page_diagnosis(driver)
            ) from exc
        try:
            icon = row.find_element(By.XPATH, ROW_ICON_XPATH)
        except NoSuchElementException as exc:
            raise RuntimeError(f"Ícone de ficha não encontrado na linha da base {pickup_base}.") from exc
        _js_click(driver, icon)
        _wait_loading(driver)
    else:
        print("[AVISO] 1. Tela Filiais não exibida (home só com o menu) - seguindo direto pelo menu Alocar Pedido.")

    print("[INFO] 2. Menu > Alocar Pedido")
    report_step("Abrindo Alocar Pedido", PROGRESS_MENU)
    _click(driver, By.CSS_SELECTOR, ALLOCATE_ORDER_MENU_SELECTOR)

    try:
        WebDriverWait(driver, timeout).until(EC.presence_of_element_located((By.ID, "fob")))
    except TimeoutException as exc:
        raise RuntimeError(f"Tela 'Alocar e Agendar Pedido' não carregou. {_page_diagnosis(driver)}") from exc
    _wait_loading(driver)


def apply_filters(driver: webdriver.Chrome, start_date: date, end_date: date, timeout: int = DEFAULT_TIMEOUT) -> None:
    """Filtra Tipo de Operação = FOB, Situação = Apenas Liberados, Data Inicial
    .. Data Final e clica na lupa."""
    print(f"[INFO] 3. Filtros FOB / Apenas Liberados / {start_date:%d/%m/%Y} .. {end_date:%d/%m/%Y}")
    report_step(f"Pesquisando os pedidos de {start_date:%d/%m} a {end_date:%d/%m}", PROGRESS_FILTER)

    fob_radio = driver.find_element(By.ID, "fob")
    if not fob_radio.is_selected():
        _js_click(driver, fob_radio)
    released_only = driver.find_element(By.ID, "ehApenasLiberados")
    if not released_only.is_selected():
        _js_click(driver, released_only)
    _fill_date_field(driver, "data-inicial", start_date.strftime("%d/%m/%Y"))
    _fill_date_field(driver, "data-final", end_date.strftime("%d/%m/%Y"))

    search_button = WebDriverWait(driver, timeout).until(EC.element_to_be_clickable((By.CSS_SELECTOR, "a.ico-search")))
    _js_click(driver, search_button)
    _wait_loading(driver)


def _fill_date_field(driver: webdriver.Chrome, element_id: str, value: str) -> None:
    _fill_input(driver, driver.find_element(By.ID, element_id), value)


def _fill_input(driver: webdriver.Chrome, field: WebElement, value: str) -> None:
    """Campos de data do portal são readonly (datepicker) e clear()/send_keys()
    derrubam 'invalid element state'. Nesses casos o valor vai pelo setter
    nativo do <input> + eventos input/change, que é o que o ng-model do
    AngularJS escuta (mesma solução do Bind-Rpa)."""
    if field.is_enabled() and not field.get_attribute("readonly"):
        try:
            field.clear()
            field.send_keys(value)
            return
        except InvalidElementStateException:
            pass
    driver.execute_script(
        """
        const el = arguments[0];
        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
        setter.call(el, arguments[1]);
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
        """,
        field,
        value,
    )
    if field.get_attribute("value") != value:
        raise RuntimeError(
            f"Campo somente leitura não aceitou o valor {value!r} (ficou {field.get_attribute('value')!r})."
        )


# --------------------------------------------------------------------------
# Passos 4-9: alocação, compartimentos e confirmação
# --------------------------------------------------------------------------
def schedule_orders(driver: webdriver.Chrome, item: dict, timeout: int = DEFAULT_TIMEOUT) -> dict:
    """Aloca os pedidos do item no veículo/motorista/horário e confirma.
    Devolve {"scheduled_orders", "skipped_orders" ({nº pedido: observação}),
    "order_notes" ({nº pedido: observação} de pedidos programados com
    ressalva), "skipped_items" (compartimentos que ficaram de fora por falta de
    saldo: [{"order_number", "compartment", "product", "message"}]),
    "scheduling_id"}; produto sem saldo não para a viagem - o resto é agendado.
    Se nenhum pedido puder ser programado, não confirma e scheduling_id fica None."""
    order_numbers = [order["number"] for order in item["orders"]]
    skipped_orders: Dict[str, str] = {}
    order_notes: Dict[str, str] = {}

    _find_and_select_orders(driver, item["load_date"], order_numbers, timeout)
    _click(driver, By.XPATH, ALLOCATE_ORDER_BUTTON_XPATH)

    departure_date = item["load_date"] or date.today().strftime("%d/%m/%Y")
    print(f"[INFO] 5. Data Saída {departure_date} / placa {item['plate']}")
    report_step(f"Buscando a placa {item['plate']}", PROGRESS_PLATE)
    _type(driver, DEPARTURE_DATE_XPATH, departure_date)
    _type(driver, PLATE_INPUT_XPATH, item["plate"])
    _click(driver, By.XPATH, PLATE_SEARCH_XPATH)  # preenche os campos do veículo automaticamente
    _handle_plate_search_result(driver, item["plate"])

    print(f"[INFO] 6. Motorista {item['driver']}")
    report_step(f"Selecionando o motorista {item['driver']}", PROGRESS_DRIVER)
    _select(
        driver,
        DRIVER_SELECT_XPATH,
        item["driver"],
        not_found_message=(
            f"Motorista '{item['driver']}' não está cadastrado na Ipiranga para a transportadora. "
            f"Cadastre o motorista no Portal Ipiranga ou troque o motorista da viagem."
        ),
    )

    print(f"[INFO] 7. Horário {item['schedule_time']}")
    report_step(f"Escolhendo o horário {item['schedule_time']}", PROGRESS_TIME)
    scheduled_time = _select_schedule_time(driver, item["schedule_time"], departure_date)

    print("[INFO] 8. Compartimentos por pedido")
    report_step("Carregando os compartimentos", PROGRESS_LOAD_START)
    scheduled_orders: List[str] = []
    skipped_items: List[dict] = []
    for order in item["orders"]:
        number = order["number"]
        _click(driver, By.XPATH, ORDER_RADIO_XPATH.format(number=number))
        loaded, skipped, in_analysis = _fill_order_compartments(
            driver, number, order["compartments"], _select_compartment_product, timeout
        )
        skipped_items.extend(skipped)
        if in_analysis:
            order_notes[number] = "Produto só disponível como 'Em Análise' na Ipiranga - programado mesmo assim."
        if loaded:
            scheduled_orders.append(number)
        else:
            skipped_orders[number] = "Saldo insuficiente na Ipiranga para todos os produtos do pedido nesta viagem."
            order_notes.pop(number, None)
            print(f"[AVISO] Pedido {number}: nenhum produto com saldo - não programado.")

    result = {
        "scheduled_orders": scheduled_orders, "skipped_orders": skipped_orders, "order_notes": order_notes,
        "skipped_items": skipped_items, "scheduling_id": None, "scheduled_time": scheduled_time,
    }
    if not scheduled_orders:
        return result

    if item.get("dry_run"):
        print("[AVISO] Programação simulada (dry_run): parando antes de Confirmar - nada foi agendado na Ipiranga.")
        return result

    print("[INFO] 9. Confirmar")
    report_step("Confirmando o agendamento na Ipiranga", PROGRESS_CONFIRM)
    stale_errors = set(_visible_error_messages(driver))
    _click(driver, By.CSS_SELECTOR, CONFIRM_BUTTON_SELECTOR)
    try:
        yes_button = WebDriverWait(driver, 5).until(EC.element_to_be_clickable((By.XPATH, YES_BUTTON_XPATH)))
        print("[INFO] Popup de compartimento vazio > Sim")
        _js_click(driver, yes_button)
        _wait_loading(driver)
    except TimeoutException:
        pass  # popup só aparece quando sobra compartimento vazio

    confirm_errors = [m for m in _visible_error_messages(driver) if m not in stale_errors]
    if confirm_errors:
        raise SchedulingError(f"A Ipiranga recusou o agendamento: {' | '.join(confirm_errors)}")

    result["scheduling_id"] = _capture_scheduling_id(driver)
    return result


def _fill_order_compartments(
    driver: webdriver.Chrome,
    order_number: str,
    compartments: Dict[str, str],
    select_product,
    timeout: int,
    use_balance: bool = True,
):
    """Preenche os compartimentos de UM pedido só até o saldo dele na Ipiranga (grade
    "Pedidos Selecionados"): compartimento que não cabe no saldo fica vazio. Se mesmo
    assim a Ipiranga disser que um produto está sem saldo, limpa os compartimentos já
    preenchidos deste pedido e seleciona de novo começando por esse produto; se ele
    falhar de novo (ou já era o primeiro), o produto está sem saldo e fica de fora.
    Devolve (compartimentos preenchidos, compartimentos que ficaram de fora
    [{"order_number", "compartment", "product", "message"}], algum só 'Em Análise').
    use_balance=False (edição): o saldo da grade desconta o que o próprio agendamento já
    tinha alocado, então só a resposta da Ipiranga decide."""
    capacities = {number: _compartment_capacity(driver, number) for number in compartments}
    priority: List[str] = []
    no_balance_products: Dict[str, str] = {}
    max_attempts = 2 * len(set(compartments.values())) + 1
    for _ in range(max_attempts):
        balance = _order_balance(driver, order_number) if use_balance else None
        if balance is not None:
            print(f"[INFO]   Pedido {order_number}: saldo na Ipiranga {balance:g} L")
        ordered = sorted(
            compartments.items(),
            key=lambda entry: (
                priority.index(entry[1]) if entry[1] in priority else len(priority),
                _compartment_sort_key(entry[0]),
            ),
        )
        filled: List[str] = []
        skipped: List[dict] = []
        any_in_analysis = False
        restart = False
        for number, product in ordered:
            skip = {"order_number": order_number, "compartment": number, "product": product}
            if product in no_balance_products:
                skipped.append({**skip, "message": no_balance_products[product]})
                continue
            capacity = capacities.get(number)
            if balance is not None and capacity is not None and capacity > balance:
                message = f"saldo do pedido na Ipiranga ({balance:g} L) não cobre o compartimento ({capacity:g} L)"
                print(f"[AVISO]   Comp-{number}: {product} - {message}; compartimento fica vazio.")
                skipped.append({**skip, "message": message})
                continue
            print(f"[INFO]   Comp-{number}: {product}")
            done_count = len(filled) + len(skipped)
            report_step(
                f"Carregando o compartimento C{number} ({product})",
                PROGRESS_LOAD_START + (PROGRESS_LOAD_END - PROGRESS_LOAD_START) * done_count // max(len(compartments), 1),
            )
            in_analysis, no_balance = _fill_compartment(driver, number, product, order_number, select_product, timeout)
            if no_balance:
                if product in priority or not filled:
                    no_balance_products[product] = no_balance
                    skipped.append({**skip, "message": no_balance})
                    continue
                priority.append(product)
                print(
                    f"[AVISO]   Pedido {order_number}: '{product}' sem saldo depois de outros produtos - limpando os "
                    f"compartimentos do pedido e selecionando de novo, começando por ele."
                )
                for filled_number in filled:
                    _clear_compartment_if_possible(driver, filled_number)
                _dismiss_error_messages(driver)
                restart = True
                break
            filled.append(number)
            any_in_analysis = any_in_analysis or in_analysis
            if balance is not None and capacity is not None:
                balance -= capacity
        if not restart:
            return filled, skipped, any_in_analysis
    raise RuntimeError(
        f"Pedido {order_number}: a seleção dos compartimentos não estabilizou em {max_attempts} tentativas "
        f"(produtos sem saldo: {', '.join(no_balance_products) or '-'})."
    )


def _compartment_sort_key(number: str):
    return (0, int(number)) if number.isdigit() else (1, number)


def _order_balance(driver: webdriver.Chrome, order_number: str) -> Optional[float]:
    """Saldo (L) do pedido na grade "Pedidos Selecionados"; None se a grade não mostrar."""
    cells = driver.find_elements(By.XPATH, ORDER_BALANCE_XPATH.format(number=order_number))
    return _parse_number(cells[0].text) if cells else None


def _compartment_capacity(driver: webdriver.Chrome, compartment: str) -> Optional[float]:
    """Capacidade (L) do rodapé "Comp-N: 5000" do card; None se não achar."""
    cards = driver.find_elements(By.XPATH, COMPARTMENT_CARD_XPATH.format(compartment=compartment))
    if not cards:
        return None
    match = re.search(rf"Comp-{re.escape(compartment)}:\s*([\d.,]+)", cards[0].text)
    return _parse_number(match.group(1)) if match else None


def _parse_number(text: str) -> Optional[float]:
    match = NUMBER_PATTERN.search(text or "")
    if not match:
        return None
    return float(match.group(0).replace(".", "").replace(",", "."))


def _fill_compartment(driver: webdriver.Chrome, compartment: str, product: str, order_number: str, select_product, timeout: int):
    """Escolhe o produto do compartimento (select_product = função da tela) e confere
    se ele FICOU no combo. Devolve (só 'Em Análise', mensagem de falta de saldo ou
    None). Quem decide é o combo, não a faixa de erro: a mensagem "Produto não possui
    mais saldo" pode chegar atrasada (de uma seleção anterior) ou reaparecer depois de
    fechada - com o produto no combo, o compartimento está preenchido. Combo desfeito
    com mensagem de saldo: limpa o compartimento e segue - o resto da viagem é agendado.
    Outro erro da Ipiranga para a viagem (SchedulingError)."""
    _dismiss_error_messages(driver)
    in_analysis = select_product(driver, compartment, product, order_number, timeout)
    # A Ipiranga valida o saldo depois da escolha ($http): dá tempo de ela desfazer o combo.
    time.sleep(COMPARTMENT_SETTLE_SECONDS)
    _wait_loading(driver)
    if _compartment_holds_product(driver, compartment, product):
        if _visible_error_messages(driver):
            print(f"[INFO]   Comp-{compartment}: mensagem de erro na tela, mas '{product}' ficou no combo - preenchido.")
            _dismiss_error_messages(driver)
        return in_analysis, None

    errors = _visible_error_messages(driver)
    if not errors:
        raise RuntimeError(
            f"Comp-{compartment}: '{product}' do pedido {order_number} não ficou selecionado e a Ipiranga não mostrou "
            f"mensagem. {_page_diagnosis(driver)}"
        )
    message = " | ".join(errors)
    if "SALDO" not in message.upper():
        raise SchedulingError(
            f"A Ipiranga recusou o produto '{product}' do pedido {order_number} no compartimento {compartment}: {message}"
        )
    print(f"[AVISO] Comp-{compartment}: '{product}' do pedido {order_number} sem saldo na Ipiranga ({message}) - "
          "compartimento fica vazio e o resto da viagem segue.")
    _clear_compartment_if_possible(driver, compartment)
    _dismiss_error_messages(driver)
    return False, message


def _visible_error_messages(driver: webdriver.Chrome) -> List[str]:
    return [e.text.strip() for e in driver.find_elements(By.XPATH, ERROR_MESSAGE_XPATH) if e.is_displayed() and e.text.strip()]


def _dismiss_error_messages(driver: webdriver.Chrome) -> None:
    """Fecha (x) as mensagens de erro visíveis: a mesma mensagem ("Produto não possui
    mais saldo disponível") pode vir de novo no próximo compartimento."""
    for message in driver.find_elements(By.XPATH, ERROR_MESSAGE_XPATH):
        if not message.is_displayed():
            continue
        close_buttons = message.find_elements(By.XPATH, ERROR_CLOSE_XPATH)
        for button in close_buttons:
            if button.is_displayed():
                try:
                    _js_click(driver, button)
                except Exception:  # noqa: BLE001 - mensagem que não fecha só impede de distinguir repetições
                    pass
                break


def _compartment_holds_product(driver: webdriver.Chrome, compartment: str, product: str) -> bool:
    """O combo do compartimento está no produto (texto "ORIGINAL ETANOL - Registrado")."""
    try:
        selected = Select(_compartment_element(driver, compartment, COMPARTMENT_PRODUCT_SELECTOR)).first_selected_option
    except Exception as exc:  # noqa: BLE001 - sem ler o combo não dá para saber se preencheu
        raise RuntimeError(f"Comp-{compartment}: não foi possível ler o combo de produto ({exc}).") from exc
    return selected.text.strip().upper().startswith(product.strip().upper())


def _clear_compartment_if_possible(driver: webdriver.Chrome, compartment: str) -> None:
    try:
        _clear_compartment(driver, compartment)
    except Exception as exc:  # noqa: BLE001 - se não há o X, o combo já ficou vazio
        print(f"[AVISO] Comp-{compartment}: não foi possível limpar ({exc}) - seguindo.")


def _find_and_select_orders(
    driver: webdriver.Chrome, load_date: Optional[str], order_numbers: List[str], timeout: int
) -> None:
    """Passos 3-4: pesquisa de FILTER_DAYS dias antes da data de carga até ela e marca
    os pedidos; se algum não aparecer, pesquisa da data de carga até FILTER_DAYS dias
    depois. A lupa recarrega a grade (e desmarca tudo), então cada janela marca todos
    os pedidos da viagem - eles precisam estar na mesma janela."""
    reference = datetime.strptime(load_date, "%d/%m/%Y").date() if load_date else date.today()
    windows = [
        (reference - timedelta(days=FILTER_DAYS), reference),
        (reference, reference + timedelta(days=FILTER_DAYS)),
    ]
    missing = order_numbers
    for position, (start_date, end_date) in enumerate(windows):
        apply_filters(driver, start_date, end_date, timeout)
        print(f"[INFO] 4. Selecionando pedidos {', '.join(order_numbers)}")
        report_step(f"Selecionando o(s) pedido(s) {', '.join(order_numbers)} na grade", PROGRESS_ORDERS)
        missing = _select_orders_in_grid(driver, order_numbers)
        if not missing:
            return
        if position < len(windows) - 1:
            next_start, next_end = windows[position + 1]
            print(
                f"[AVISO] Pedido(s) {', '.join(missing)} não encontrado(s) entre {start_date:%d/%m/%Y} e "
                f"{end_date:%d/%m/%Y} - pesquisando de {next_start:%d/%m/%Y} a {next_end:%d/%m/%Y}."
            )

    first_start, last_end = windows[0][0], windows[-1][1]
    raise SchedulingError(
        f"Pedido(s) {', '.join(missing)} não está(ão) liberado(s) na Ipiranga (FOB) entre {first_start:%d/%m/%Y} "
        f"e {last_end:%d/%m/%Y} ({FILTER_DAYS} dias antes e depois da data de carga). Confira o número do pedido e a "
        "liberação na Ipiranga.",
        f"última pesquisa: {windows[-1][0]:%d/%m/%Y} .. {last_end:%d/%m/%Y}. {_page_diagnosis(driver)}",
    )


def _select_orders_in_grid(driver: webdriver.Chrome, order_numbers: List[str]) -> List[str]:
    """Marca na grade as linhas de cada pedido e devolve os que não apareceram."""
    try:
        WebDriverWait(driver, ORDER_ROW_TIMEOUT).until(
            EC.visibility_of_element_located((By.CSS_SELECTOR, GRID_SEARCH_SELECTOR))
        )
    except TimeoutException:
        # O campo 'Pesquisar' só existe quando a pesquisa trouxe algum pedido.
        return list(order_numbers)

    missing: List[str] = []
    for number in order_numbers:
        search_field = driver.find_element(By.CSS_SELECTOR, GRID_SEARCH_SELECTOR)
        _fill_input(driver, search_field, number)
        _wait_loading(driver)
        try:
            # O filtro é por "contém" (61975 também traz 619750): marca só as linhas cujo
            # Pedido é exatamente o número - cada produto do pedido é uma linha.
            checkboxes = WebDriverWait(driver, ORDER_ROW_TIMEOUT).until(
                lambda d: d.find_elements(By.XPATH, ORDER_CHECKBOXES_XPATH.format(number=number))
            )
        except TimeoutException:
            missing.append(number)
            continue
        for checkbox in checkboxes:
            if not checkbox.is_selected():
                _js_click(driver, checkbox)
    return missing


def _schedule_time_select(driver: webdriver.Chrome) -> Select:
    """Combo Horários com a grade carregada (id="horarios"; sem ele, o combo depois do rótulo)."""
    def loaded_select(d):
        for by, locator in ((By.ID, SCHEDULE_TIME_SELECT_ID), (By.XPATH, SCHEDULE_TIME_SELECT_XPATH)):
            elements = d.find_elements(by, locator)
            if elements and any(TIME_PATTERN.search(o.text) for o in Select(elements[0]).options):
                return elements[0]
        return False

    try:
        return Select(WebDriverWait(driver, DEFAULT_TIMEOUT).until(loaded_select))
    except TimeoutException as exc:
        raise SchedulingError(
            "A Ipiranga não mostrou nenhum horário disponível para o agendamento (combo Horários vazio).",
            f"combo Horários sem opções em {DEFAULT_TIMEOUT}s. {_page_diagnosis(driver)}",
        ) from exc


def _select_schedule_time(driver: webdriver.Chrome, wanted_time: str, departure_date: str, keep_if_selected: bool = False) -> str:
    """Combo Horários: a opção que começa no horário planejado; se não houver, a livre
    mais próxima a até MAX_SCHEDULE_TIME_DIFF_MINUTES (no empate, a mais cedo); fora
    disso, erro para o usuário. keep_if_selected: na edição, se o combo já está no
    horário desejado, não mexe. Devolve o horário "HH:MM" agendado (início da opção) -
    vai para o portal (scheduledTime) quando difere do planejado."""
    select = _schedule_time_select(driver)
    current = TIME_PATTERN.search(select.first_selected_option.text or "")
    if keep_if_selected and current and current.group(0) == wanted_time:
        print(f"[INFO] Horário {select.first_selected_option.text.strip()} já selecionado.")
        return wanted_time

    target = _minutes(wanted_time)
    candidates = []
    for option in select.options:
        match = TIME_PATTERN.search(option.text)
        if not match or not option.is_enabled():
            continue
        start = match.group(0)
        diff = abs(_minutes(start) - target)
        if diff <= MAX_SCHEDULE_TIME_DIFF_MINUTES:
            candidates.append((diff, _minutes(start), option))
    if not candidates:
        free_times = [o.text.strip() for o in select.options if TIME_PATTERN.search(o.text)]
        raise SchedulingError(
            f"Nenhum horário disponível na Ipiranga em {departure_date} a até {MAX_SCHEDULE_TIME_DIFF_MINUTES} min "
            f"de {wanted_time}. Escolha outro horário de carregamento para a viagem.",
            f"horários livres: {free_times}",
        )
    option = min(candidates, key=lambda c: (c[0], c[1]))[2]
    select.select_by_value(option.get_attribute("value"))
    _wait_loading(driver)

    selected_text = _schedule_time_select(driver).first_selected_option.text.strip()
    match = TIME_PATTERN.search(selected_text)
    if not match:
        raise RuntimeError(f"Combo Horários ficou em '{selected_text}', sem horário reconhecível (esperado {wanted_time}).")
    scheduled_time = match.group(0)
    if scheduled_time != wanted_time:
        print(f"[AVISO] Horário {wanted_time} indisponível na Ipiranga; agendado no mais próximo, '{selected_text}'.")
    else:
        print(f"[OK] Horário selecionado: {selected_text}")
    return scheduled_time


def _minutes(hhmm: str) -> int:
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


def _handle_plate_search_result(driver: webdriver.Chrome, plate: str) -> None:
    """A lupa da Placa pode devolver erro na página (ex.: veículo não
    cadastrado -> não dá para seguir) ou o modal 'Alerta' (ex.: documentos do
    veículo vencidos -> o portal permite continuar com Confirmar)."""
    def visible_text(selector: str) -> str:
        return " ".join(
            e.text.strip() for e in driver.find_elements(By.CSS_SELECTOR, selector) if e.is_displayed() and e.text.strip()
        )

    try:
        WebDriverWait(driver, PLATE_SEARCH_RESULT_TIMEOUT).until(
            lambda d: visible_text(PAGE_ERROR_SELECTOR) or visible_text(ALERT_MODAL_SELECTOR)
        )
    except TimeoutException:
        return  # placa aceita sem aviso

    page_error = visible_text(PAGE_ERROR_SELECTOR)
    if page_error:
        raise SchedulingError(f"Placa {plate} recusada pela Ipiranga: {page_error}")

    alert_text = visible_text(ALERT_MODAL_BODY_SELECTOR) or visible_text(ALERT_MODAL_SELECTOR)
    print(f"[AVISO] Alerta do portal para a placa {plate}: {alert_text} - clicando em Confirmar.")
    _click(driver, By.CSS_SELECTOR, ALERT_MODAL_CONFIRM_SELECTOR)


def _select_compartment_product(
    driver: webdriver.Chrome, compartment: str, product: str, order_number: str, timeout: int
) -> bool:
    """Escolhe no card do compartimento a opção do produto deste pedido: a
    'Registrado'; se só houver 'Em Análise', usa essa (ER) e devolve True para
    o chamador registrar a observação."""
    xpath = COMPARTMENT_SELECT_XPATH.format(compartment=compartment)
    try:
        select = Select(WebDriverWait(driver, timeout).until(EC.presence_of_element_located((By.XPATH, xpath))))
    except TimeoutException as exc:
        raise SchedulingError(
            f"O veículo não tem o compartimento {compartment} na Ipiranga. Confira os compartimentos da viagem.",
            "card 'Comp-N' não encontrado na seção Compartimentos",
        ) from exc

    candidates = [
        option for option in select.options
        if (option.get_attribute("value") or "").startswith(f"{order_number}:")
        and option.text.strip().upper().startswith(product.strip().upper())
    ]
    registered = [o for o in candidates if "REGISTRADO" in o.text.upper()]
    in_analysis = [o for o in candidates if "ANÁLISE" in o.text.upper() or "ANALISE" in o.text.upper()]
    chosen = (registered or in_analysis or [None])[0]
    if chosen is None:
        raise SchedulingError(
            f"Produto '{product}' do pedido {order_number} não está disponível na Ipiranga para o compartimento "
            f"{compartment}.",
            f"opções do combo: {[o.text.strip() for o in select.options]}",
        )

    select.select_by_value(chosen.get_attribute("value"))
    _wait_loading(driver)
    if not registered:
        print(f"[AVISO] Pedido {order_number}: '{product}' só está como 'Em Análise' - usando essa e registrando observação.")
        return True
    return False


def _capture_scheduling_id(driver: webdriver.Chrome) -> Optional[str]:
    try:
        text = WebDriverWait(driver, DEFAULT_TIMEOUT).until(
            EC.visibility_of_element_located((By.XPATH, SCHEDULING_ID_XPATH))
        ).text
    except TimeoutException:
        text = driver.find_element(By.TAG_NAME, "body").text
    match = re.search(r"[Aa]gendamento\D{0,30}(\d{4,})", text)
    return match.group(1) if match else None


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _js_click(driver: webdriver.Chrome, element: WebElement) -> None:
    # Clique via JS: o clique nativo pode ser interceptado por elementos vizinhos (layout responsivo).
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'}); arguments[0].click();", element)


def _click(driver: webdriver.Chrome, by: str, selector: str, timeout: int = DEFAULT_TIMEOUT) -> WebElement:
    try:
        element = WebDriverWait(driver, timeout).until(EC.element_to_be_clickable((by, selector)))
    except TimeoutException as exc:
        raise RuntimeError(f"Elemento não ficou clicável em {timeout}s: {selector}. URL atual: {driver.current_url}") from exc
    _js_click(driver, element)
    _wait_loading(driver)
    return element


def _type(driver: webdriver.Chrome, xpath: str, text: str, timeout: int = DEFAULT_TIMEOUT) -> None:
    try:
        field = WebDriverWait(driver, timeout).until(EC.visibility_of_element_located((By.XPATH, xpath)))
    except TimeoutException as exc:
        raise RuntimeError(f"Campo não apareceu em {timeout}s: {xpath}. URL atual: {driver.current_url}") from exc
    _fill_input(driver, field, text)


def _select(
    driver: webdriver.Chrome,
    xpath: str,
    text: str,
    timeout: int = DEFAULT_TIMEOUT,
    not_found_message: Optional[str] = None,
) -> None:
    """Seleciona pelo texto exato; se não houver, pela opção igual ou que contém o
    texto ignorando acentos e maiúsculas (JOÃO = JOAO). Sem a opção, levanta
    SchedulingError com not_found_message (quando informado) - opção ausente é dado
    da viagem, não falha técnica."""
    try:
        select = Select(WebDriverWait(driver, timeout).until(EC.presence_of_element_located((By.XPATH, xpath))))
    except TimeoutException as exc:
        raise RuntimeError(f"Combo não apareceu em {timeout}s: {xpath}. URL atual: {driver.current_url}") from exc
    try:
        select.select_by_visible_text(text)
    except NoSuchElementException:
        wanted = normalize_text(text)
        option = next((o for o in select.options if normalize_text(o.text) == wanted), None) or next(
            (o for o in select.options if wanted in normalize_text(o.text)), None
        )
        if option is None:
            options = [o.text for o in select.options]
            if not_found_message:
                raise SchedulingError(not_found_message, f"opções do combo: {options}")
            raise RuntimeError(f"Opção '{text}' não encontrada no combo {xpath}: {options}")
        option.click()
    _wait_loading(driver)


def _wait_loading(driver: webdriver.Chrome, timeout: int = DEFAULT_TIMEOUT) -> None:
    """O portal exibe 'Aguarde alguns instantes...' durante chamadas
    assíncronas (Angular $http). Se não sumir a tempo, segue - o próximo
    passo falha com contexto se a tela realmente não carregou."""
    time.sleep(0.5)  # dá tempo do overlay aparecer
    try:
        WebDriverWait(driver, timeout).until_not(
            lambda d: any(e.is_displayed() for e in d.find_elements(By.XPATH, LOADING_TEXT_XPATH))
        )
    except TimeoutException:
        print(f"[AVISO] 'Aguarde alguns instantes' não sumiu em {timeout}s - seguindo.")


# --------------------------------------------------------------------------
# Edição de um agendamento existente (fila de edição do portal)
# --------------------------------------------------------------------------
# Seletores da Gestão da Agenda e da tela "Editar Alocação" (de automacao_agendamento.py).
SCHEDULE_MANAGEMENT_MENU_XPATH = "//a[.//span[normalize-space()='Gestão da Agenda']]"
# Só a coluna Nome (td nome-coluna="nomeUnidadeOperacional", confirmado via DOM): o mesmo
# nome aparece na coluna Núcleo de outras filiais (ex.: Base De Gov. Valadares, núcleo Base De Betim).
SCHEDULE_BASE_ICON_XPATH = (
    "//tr[td[@nome-coluna='nomeUnidadeOperacional'][normalize-space()='{base}']]"
    "//span[contains(@class,'ico-doc-text-option')]"
)
SCHEDULE_DATE_ID = "data"
# Coluna 2 da grade da Gestão da Agenda = ID do agendamento.
SCHEDULING_CHECKBOX_XPATH = "//tr[td[2][normalize-space()='{scheduling_id}']]//input[@name='check-option']"
EDIT_SCHEDULING_BUTTON_ID = "btn-editar"
EDIT_ALLOCATION_LINK_SELECTOR = "a[ng-click='vm.modal.editarAlocacao()']"
EDIT_PLATE_INPUT_ID = "filtroPlaca"
EDIT_PLATE_SEARCH_SELECTOR = "a[ng-click='vm.pesquisarPlaca()']"
EDIT_VEHICLE_SELECT_SELECTOR = "select[ng-model='vm.veiculo']"
EDIT_DRIVER_SELECT_SELECTOR = "select[ng-model='vm.alocacao.motorista']"
COMPARTMENT_PRODUCT_SELECTOR = "select[ng-model='compartimento.grupoProduto']"
CLEAR_COMPARTMENT_SELECTOR = "a[ng-click='vm.limparCompartimento(compartimento)']"
COMPARTMENT_CARD_XPATH = (
    "//div[@ng-repeat='compartimento in vm.alocacao.compartimentos']"
    "[.//*[contains(normalize-space(text()), 'Comp-{compartment}:')]]"
)
EDITABLE_WAIT_SECONDS = 10
# Modal "Motivo / Justificativa" depois do Confirmar da edição (confirmado via DOM):
# <ipp-modal-justificativa-edicao> com o combo Motivo e <textarea id="justificativa">.
JUSTIFICATION_MODAL_TAG = "ipp-modal-justificativa-edicao"
# Combo Motivo: <select id="motivo" ng-model="vm.dados.motivo"> (confirmado via DOM).
JUSTIFICATION_REASON_SELECT_XPATH = f"//{JUSTIFICATION_MODAL_TAG}//select[@id='motivo']"
JUSTIFICATION_TEXT_ID = "justificativa"
JUSTIFICATION_CONFIRM_XPATH = (
    f"//{JUSTIFICATION_MODAL_TAG}//div[contains(@class,'modal-footer')]"
    "//*[self::a or self::button][contains(normalize-space(.),'Confirmar')]"
)
# Motivo usado em toda edição feita pelo robô (pedido da operação).
EDIT_REASON = "Ajuste do Volume"
# Exclusão (confirmado via DOM): lixeira <a id="btn-remover" ng-click="vm.excluirAgendamento()">
# (desabilitada até marcar um agendamento que pode ser excluído) e modal "Excluir Agendamento N"
# com o mesmo combo Motivo (select#motivo) e textarea#justificativa.
DELETE_SCHEDULING_BUTTON_ID = "btn-remover"
DELETE_REASON = "Edição - Alteração do pré-agendamento"
REASON_SELECT_ID = "motivo"
REASON_MODAL_CONFIRM_XPATH = (
    "./ancestor::*[contains(@class,'modal-window') or self::ipp-modal][1]"
    "//div[contains(@class,'modal-footer')]//*[self::a or self::button][contains(normalize-space(.),'Confirmar')]"
)
PROGRESS_DELETE = 60
# Quanto esperar o popup "Sim" (compartimento vazio) ou o modal de justificativa depois de Confirmar.
AFTER_CONFIRM_WAIT_SECONDS = 10
JUSTIFICATION_MAX_LENGTH = 900


def edit_scheduling(driver: webdriver.Chrome, home_url: str, item: dict, timeout: int = DEFAULT_TIMEOUT) -> dict:
    """Altera um agendamento já existente no WAAgendamento com o que mudou na viagem
    (item["changes"], calculado no GetDataModule). Só mexe no que mudou: motorista
    trocado -> só o motorista; caminhão trocado -> placa/veículo e todos os
    compartimentos de novo; compartimento alterado -> só esse compartimento.
    Devolve {"changes": [descrição do que foi alterado], "scheduling_id"}; lista
    vazia = nada a alterar na Ipiranga (o navegador nem é usado)."""
    changes = item["changes"]
    scheduling_id = item.get("scheduling_id")
    _check_editable_changes(item)

    plate_changed = bool(changes["plate"])
    compartments_to_fill = (
        _current_compartments(item)
        if plate_changed
        else {number: new for number, (_, new) in changes["compartments"].items() if new}
    )
    compartments_to_clear = [] if plate_changed else [number for number, (old, new) in changes["compartments"].items() if old]
    if not plate_changed and not changes["driver"] and not changes["time"] and not changes["compartments"]:
        print("[INFO] Nada que a Ipiranga recebe mudou na viagem - agendamento mantido como está.")
        return {"changes": [], "scheduling_id": scheduling_id}
    if not scheduling_id:
        raise SchedulingError(
            "A viagem foi alterada, mas o ID do agendamento na Ipiranga não foi registrado no portal - o robô não "
            "consegue localizar o agendamento para editar. Altere o agendamento manualmente na Ipiranga."
        )

    _open_scheduling_for_edit(driver, home_url, item["pickup_base"], changes["scheduling_date"], scheduling_id, timeout)

    done: List[str] = []
    if plate_changed:
        old_plate, new_plate = changes["plate"]
        print(f"[INFO] Placa {old_plate or '(atual)'} -> {new_plate}: limpando os compartimentos e trocando o veículo")
        report_step(f"Trocando o veículo para a placa {new_plate}", PROGRESS_PLATE)
        _clear_all_compartments(driver)
        _change_vehicle(driver, new_plate, timeout)
        done.append(f"placa {old_plate} -> {new_plate}" if old_plate else f"placa {new_plate}")

    # Depois da troca de veículo o combo Motorista pode voltar a "Selecione...":
    # nesse caso o motorista (mesmo sem ter mudado) precisa ser escolhido de novo.
    if changes["driver"] or plate_changed:
        report_step(f"Selecionando o motorista {item['driver']}", PROGRESS_DRIVER)
        if _ensure_driver(driver, item["driver"], timeout) and changes["driver"]:
            old_driver = changes["driver"][0]
            done.append(f"motorista {old_driver} -> {item['driver']}" if old_driver else f"motorista {item['driver']}")

    # A tela "Editar Alocação" abre com o combo Horários em "Selecione...": mesmo sem
    # mudança de horário ele precisa ser escolhido de novo (o que a Ipiranga já tinha aceitado).
    wanted_time = item["schedule_time"] if changes["time"] else (item.get("distributor_scheduled_time") or item["schedule_time"])
    print(f"[INFO] Horário {wanted_time}")
    report_step(f"Escolhendo o horário {wanted_time}", PROGRESS_TIME)
    scheduled_time = _select_schedule_time(
        driver, wanted_time, changes["scheduling_date"], keep_if_selected=not changes["time"]
    )
    if changes["time"]:
        done.append(f"horário {changes['time'][0]} -> {scheduled_time}")

    for number in compartments_to_clear:
        print(f"[INFO] Comp-{number}: limpando")
        _clear_compartment(driver, number)
    order_notes: Dict[str, str] = {}
    skipped_items: List[dict] = []
    fill_by_order: Dict[str, Dict[str, str]] = {}
    for number, (order_number, product) in compartments_to_fill.items():
        fill_by_order.setdefault(order_number, {})[number] = product
    for order_number, order_compartments in fill_by_order.items():
        radios = driver.find_elements(By.XPATH, ORDER_RADIO_XPATH.format(number=order_number))
        if radios:
            _js_click(driver, radios[0])
            _wait_loading(driver)
        _, skipped, in_analysis = _fill_order_compartments(
            driver, order_number, order_compartments, _select_edit_compartment_product, timeout, use_balance=False
        )
        skipped_items.extend(skipped)
        if in_analysis:
            order_notes[order_number] = "Produto só disponível como 'Em Análise' na Ipiranga - alterado mesmo assim."
    if compartments_to_fill and len(skipped_items) == len(compartments_to_fill) and plate_changed:
        raise SchedulingError(
            "Nenhum produto da viagem tem saldo na Ipiranga para carregar no veículo novo - o agendamento não foi "
            f"alterado. Itens: {', '.join(sorted({s['product'] for s in skipped_items}))}."
        )
    if plate_changed:
        done.append("compartimentos realocados no veículo novo")
    else:
        done.extend(
            f"Comp-{number}: {_describe_compartment(old)} -> {_describe_compartment(new)}"
            for number, (old, new) in changes["compartments"].items()
            if number not in {s["compartment"] for s in skipped_items}
        )
    done.extend(f"Comp-{s['compartment']}: {s['product']} sem saldo - não carregado" for s in skipped_items)

    result = {
        "changes": done, "scheduling_id": scheduling_id, "order_notes": order_notes,
        "skipped_items": skipped_items, "scheduled_time": scheduled_time,
    }
    if item.get("dry_run"):
        print("[AVISO] Edição simulada (dry_run): parando antes de Confirmar - nada foi alterado na Ipiranga.")
        return result

    print("[INFO] Confirmar alteração")
    report_step("Confirmando a alteração na Ipiranga", PROGRESS_CONFIRM)
    stale_errors = set(_visible_error_messages(driver))
    _click(driver, By.CSS_SELECTOR, CONFIRM_BUTTON_SELECTOR)
    justification = _edit_justification(done, item.get("edit_requested_by"))
    _answer_after_confirm_popups(driver, justification)
    confirm_errors = [m for m in _visible_error_messages(driver) if m not in stale_errors]
    if confirm_errors:
        raise SchedulingError(f"A Ipiranga recusou a alteração do agendamento {scheduling_id}: {' | '.join(confirm_errors)}")
    return result


def _edit_justification(done: List[str], requested_by: Optional[str]) -> str:
    """Justificativa da edição na Ipiranga: o que foi alterado e quem pediu (usuário
    do Portal Bindi Log que liberou a viagem alterada) + "via Priortec"."""
    changes = "; ".join(done) or "ajuste da alocação"
    requester = (requested_by or "").strip() or "usuário do Portal Bindi Log"
    text = f"Alterado: {changes}. Solicitado por {requester} via Priortec."
    return text if len(text) <= JUSTIFICATION_MAX_LENGTH else text[: JUSTIFICATION_MAX_LENGTH - 3] + "..."


def _answer_after_confirm_popups(driver: webdriver.Chrome, justification: str) -> None:
    """Depois do Confirmar da edição podem vir, em qualquer ordem: o popup "Sim"
    (compartimento vazio) e o modal Motivo/Justificativa (obrigatório na edição)."""
    def next_popup(d):
        if d.find_elements(By.ID, JUSTIFICATION_TEXT_ID) and d.find_element(By.ID, JUSTIFICATION_TEXT_ID).is_displayed():
            return "justification"
        if any(e.is_displayed() and e.is_enabled() for e in d.find_elements(By.XPATH, YES_BUTTON_XPATH)):
            return "yes"
        return False

    justified = False
    for _ in range(3):
        try:
            popup = WebDriverWait(driver, AFTER_CONFIRM_WAIT_SECONDS).until(next_popup)
        except TimeoutException:
            break
        if popup == "yes":
            print("[INFO] Popup de compartimento vazio > Sim")
            _js_click(driver, next(e for e in driver.find_elements(By.XPATH, YES_BUTTON_XPATH) if e.is_displayed()))
            _wait_loading(driver)
            continue
        _fill_edit_justification(driver, justification)
        justified = True
        break
    if not justified:
        print("[AVISO] O modal Motivo/Justificativa não apareceu depois de Confirmar - seguindo.")


def _fill_edit_justification(driver: webdriver.Chrome, justification: str) -> None:
    print(f"[INFO] Motivo '{EDIT_REASON}' | Justificativa: {justification}")
    report_step("Informando o motivo e a justificativa da alteração", PROGRESS_JUSTIFICATION)
    reason_select = WebDriverWait(driver, DEFAULT_TIMEOUT).until(
        EC.element_to_be_clickable((By.XPATH, JUSTIFICATION_REASON_SELECT_XPATH))
    )
    # O combo abre fechado e as opções só ficam disponíveis depois do clique.
    _js_click(driver, reason_select)
    wanted = normalize_text(EDIT_REASON)
    try:
        option = WebDriverWait(driver, DEFAULT_TIMEOUT).until(
            lambda d: next(
                (o for o in Select(d.find_element(By.XPATH, JUSTIFICATION_REASON_SELECT_XPATH)).options
                 if wanted in normalize_text(o.text)),
                False,
            )
        )
    except TimeoutException as exc:
        options = [o.text.strip() for o in Select(driver.find_element(By.XPATH, JUSTIFICATION_REASON_SELECT_XPATH)).options]
        raise RuntimeError(f"Motivo '{EDIT_REASON}' não encontrado no modal de justificativa. Opções: {options}") from exc
    Select(driver.find_element(By.XPATH, JUSTIFICATION_REASON_SELECT_XPATH)).select_by_visible_text(option.text)
    _wait_loading(driver)

    text_area = WebDriverWait(driver, DEFAULT_TIMEOUT).until(
        EC.element_to_be_clickable((By.ID, JUSTIFICATION_TEXT_ID))
    )
    text_area.clear()
    text_area.send_keys(justification)

    _click(driver, By.XPATH, JUSTIFICATION_CONFIRM_XPATH)
    try:
        WebDriverWait(driver, DEFAULT_TIMEOUT).until_not(
            lambda d: any(e.is_displayed() for e in d.find_elements(By.ID, JUSTIFICATION_TEXT_ID))
        )
    except TimeoutException as exc:
        raise RuntimeError(
            f"Modal Motivo/Justificativa não fechou depois de Confirmar. {_page_diagnosis(driver)}"
        ) from exc
    print("[OK] Justificativa da edição confirmada.")


def delete_scheduling(driver: webdriver.Chrome, home_url: str, item: dict, timeout: int = DEFAULT_TIMEOUT) -> dict:
    """Exclui o agendamento de uma viagem excluída no portal: Gestão da Agenda > base >
    data > marca o ID > lixeira > Motivo "Edição - Alteração do pré-agendamento" +
    justificativa "Excluído por <usuário> via Priortec." > Confirmar.
    Devolve {"deleted": True, "note"}; note preenchido quando o agendamento já não
    estava na Gestão da Agenda (nada a excluir)."""
    scheduling_id = item.get("scheduling_id")
    if not scheduling_id:
        raise SchedulingError(
            "O quadro foi excluído no portal, mas o ID do agendamento na Ipiranga não foi registrado - o robô não "
            "consegue localizar o agendamento. Exclua manualmente na Ipiranga."
        )
    found = _select_scheduling_in_agenda(
        driver, home_url, item["pickup_base"], item["load_date"], scheduling_id, timeout, missing_ok=True
    )
    if not found:
        note = (
            f"Agendamento {scheduling_id} não encontrado na Gestão da Agenda da Ipiranga em {item['load_date']} - "
            "já estava excluído."
        )
        print(f"[AVISO] {note}")
        return {"deleted": True, "note": note}

    try:
        WebDriverWait(driver, EDITABLE_WAIT_SECONDS).until(
            lambda d: "disabled" not in (d.find_element(By.ID, DELETE_SCHEDULING_BUTTON_ID).get_attribute("class") or "")
        )
    except TimeoutException as exc:
        raise SchedulingError(
            f"O agendamento {scheduling_id} não pode ser excluído na Ipiranga (lixeira desabilitada - a situação "
            "dele não permite exclusão, ex.: já faturado/carregado). Trate manualmente com a Ipiranga."
        ) from exc

    print(f"[INFO] Excluindo o agendamento {scheduling_id} (lixeira)")
    report_step(f"Excluindo o agendamento {scheduling_id} na Ipiranga", PROGRESS_DELETE)
    stale_errors = set(_visible_error_messages(driver))
    _click(driver, By.ID, DELETE_SCHEDULING_BUTTON_ID)
    requester = (item.get("requested_by") or "").strip() or "usuário do Portal Bindi Log"
    if item.get("dry_run"):
        print("[AVISO] Exclusão simulada (dry_run): parando no modal de exclusão - nada foi excluído na Ipiranga.")
        return {"deleted": False, "note": "simulação"}
    report_step("Informando o motivo e a justificativa da exclusão", PROGRESS_CONFIRM)
    _fill_reason_modal(driver, DELETE_REASON, f"Excluído por {requester} via Priortec.")

    errors = [m for m in _visible_error_messages(driver) if m not in stale_errors]
    if errors:
        raise SchedulingError(f"A Ipiranga recusou a exclusão do agendamento {scheduling_id}: {' | '.join(errors)}")
    try:
        WebDriverWait(driver, timeout).until_not(
            lambda d: d.find_elements(By.XPATH, SCHEDULING_CHECKBOX_XPATH.format(scheduling_id=scheduling_id))
        )
    except TimeoutException:
        print(f"[AVISO] O agendamento {scheduling_id} ainda aparece na grade depois de excluir - conferir na Ipiranga.")
    print(f"[OK] Agendamento {scheduling_id} excluído na Ipiranga.")
    return {"deleted": True, "note": ""}


def _fill_reason_modal(driver: webdriver.Chrome, reason: str, justification: str) -> None:
    """Modal Motivo/Justificativa da Ipiranga (exclusão): combo select#motivo (abre
    fechado - clicar antes), textarea#justificativa e o Confirmar do mesmo modal. A
    página guarda outros modais com os mesmos ids escondidos: vale o visível."""
    print(f"[INFO] Motivo '{reason}' | Justificativa: {justification}")

    def visible(by, locator):
        return lambda d: next((e for e in d.find_elements(by, locator) if e.is_displayed()), False)

    try:
        reason_select = WebDriverWait(driver, DEFAULT_TIMEOUT).until(visible(By.ID, REASON_SELECT_ID))
    except TimeoutException as exc:
        raise RuntimeError(f"Modal de exclusão (Motivo/Justificativa) não abriu. {_page_diagnosis(driver)}") from exc
    _js_click(driver, reason_select)
    wanted = normalize_text(reason)
    try:
        option = WebDriverWait(driver, DEFAULT_TIMEOUT).until(
            lambda d: next((o for o in Select(reason_select).options if normalize_text(o.text) == wanted), False)
            or next((o for o in Select(reason_select).options if wanted in normalize_text(o.text)), False)
        )
    except TimeoutException as exc:
        options = [o.text.strip() for o in Select(reason_select).options]
        raise RuntimeError(f"Motivo '{reason}' não encontrado no modal. Opções: {options}") from exc
    Select(reason_select).select_by_visible_text(option.text)
    _wait_loading(driver)

    text_area = WebDriverWait(driver, DEFAULT_TIMEOUT).until(visible(By.ID, JUSTIFICATION_TEXT_ID))
    text_area.clear()
    text_area.send_keys(justification)

    confirm_buttons = [b for b in text_area.find_elements(By.XPATH, REASON_MODAL_CONFIRM_XPATH) if b.is_displayed()]
    if not confirm_buttons:
        raise RuntimeError(f"Botão Confirmar do modal Motivo/Justificativa não encontrado. {_page_diagnosis(driver)}")
    _js_click(driver, confirm_buttons[0])
    _wait_loading(driver)
    try:
        WebDriverWait(driver, DEFAULT_TIMEOUT).until_not(
            lambda d: any(e.is_displayed() for e in d.find_elements(By.ID, JUSTIFICATION_TEXT_ID))
        )
    except TimeoutException as exc:
        raise RuntimeError(f"Modal Motivo/Justificativa não fechou depois de Confirmar. {_page_diagnosis(driver)}") from exc


def _check_editable_changes(item: dict) -> None:
    """A tela "Editar Alocação" troca veículo, motorista, horário e produtos dos
    compartimentos; data e pedidos do agendamento não passam por ela."""
    changes = item["changes"]
    unsupported = []
    if changes["date"]:
        unsupported.append(f"data {changes['date'][0]} -> {changes['date'][1]}")
    if changes["added_orders"]:
        unsupported.append(f"pedido(s) incluído(s): {', '.join(changes['added_orders'])}")
    if changes["removed_orders"]:
        unsupported.append(f"pedido(s) retirado(s): {', '.join(changes['removed_orders'])}")
    if unsupported:
        raise SchedulingError(
            f"A edição pelo robô não altera {'; '.join(unsupported)} de um agendamento já feito na Ipiranga. "
            f"Faça essa alteração manualmente no agendamento {item.get('scheduling_id') or ''} da Ipiranga "
            "(ou cancele-o e agende de novo)."
        )


def _current_compartments(item: dict) -> Dict[str, tuple]:
    return {
        number: (order["number"], product)
        for order in item["orders"]
        for number, product in order["compartments"].items()
    }


def _describe_compartment(value: Optional[tuple]) -> str:
    return f"{value[1]} (pedido {value[0]})" if value else "vazio"


def _select_scheduling_in_agenda(
    driver: webdriver.Chrome,
    home_url: str,
    pickup_base: str,
    scheduling_date: str,
    scheduling_id: str,
    timeout: int,
    missing_ok: bool = False,
) -> bool:
    """Gestão da Agenda > ícone de lista da Base de Retiro > data do agendamento >
    marca o agendamento pelo ID (coluna 2 da grade). Devolve False só com missing_ok e
    o agendamento fora da grade nessa data (na exclusão: já excluído)."""
    driver.get(home_url)
    try:
        WebDriverWait(driver, timeout).until(_is_logged_in)
    except TimeoutException as exc:
        raise RuntimeError(f"Tela principal do portal não carregou. {_page_diagnosis(driver)}") from exc

    print(f"[INFO] Gestão da Agenda > base {pickup_base}")
    report_step(f"Abrindo a Gestão da Agenda da base {pickup_base}", PROGRESS_BASE)
    _click(driver, By.XPATH, SCHEDULE_MANAGEMENT_MENU_XPATH)
    try:
        icon = WebDriverWait(driver, timeout).until(
            EC.element_to_be_clickable((By.XPATH, SCHEDULE_BASE_ICON_XPATH.format(base=pickup_base)))
        )
    except TimeoutException as exc:
        raise SchedulingError(
            f"Base de retiro '{pickup_base}' não encontrada na Gestão da Agenda da Ipiranga.", _page_diagnosis(driver)
        ) from exc
    _js_click(driver, icon)
    _wait_loading(driver)

    print(f"[INFO] Data {scheduling_date} > agendamento {scheduling_id}")
    report_step(f"Procurando o agendamento {scheduling_id} em {scheduling_date}", PROGRESS_FILTER)
    try:
        date_field = WebDriverWait(driver, timeout).until(EC.presence_of_element_located((By.ID, SCHEDULE_DATE_ID)))
    except TimeoutException as exc:
        raise RuntimeError(f"Campo de data da Gestão da Agenda não apareceu. {_page_diagnosis(driver)}") from exc
    if date_field.get_attribute("value") != scheduling_date:
        _set_ng_model(driver, date_field, scheduling_date)
    try:
        WebDriverWait(driver, timeout).until(
            lambda d: d.find_element(By.ID, SCHEDULE_DATE_ID).get_attribute("value") == scheduling_date
        )
    except TimeoutException as exc:
        raise RuntimeError(
            f"Data da Gestão da Agenda não ficou {scheduling_date} "
            f"(ficou {driver.find_element(By.ID, SCHEDULE_DATE_ID).get_attribute('value')!r})."
        ) from exc
    _wait_loading(driver)

    try:
        checkbox = WebDriverWait(driver, timeout).until(
            EC.presence_of_element_located((By.XPATH, SCHEDULING_CHECKBOX_XPATH.format(scheduling_id=scheduling_id)))
        )
    except TimeoutException as exc:
        if missing_ok:
            return False
        raise SchedulingError(
            f"Agendamento {scheduling_id} não encontrado na Gestão da Agenda da Ipiranga em {scheduling_date}. "
            "Confira se ele ainda existe (pode ter sido cancelado ou já carregado).",
            _page_diagnosis(driver),
        ) from exc
    if not checkbox.is_selected():
        _js_click(driver, checkbox)
    return True


def _open_scheduling_for_edit(
    driver: webdriver.Chrome, home_url: str, pickup_base: str, scheduling_date: str, scheduling_id: str, timeout: int
) -> None:
    """Gestão da Agenda > ícone de lista da Base de Retiro > data do agendamento >
    marca o agendamento pelo ID > Editar Agendamento > Editar Alocação."""
    _select_scheduling_in_agenda(driver, home_url, pickup_base, scheduling_date, scheduling_id, timeout)
    # O lápis só habilita quando o agendamento é editável (ex.: 'Agendamento Liberado').
    try:
        WebDriverWait(driver, EDITABLE_WAIT_SECONDS).until(
            lambda d: "disabled" not in (d.find_element(By.ID, EDIT_SCHEDULING_BUTTON_ID).get_attribute("class") or "")
        )
    except TimeoutException as exc:
        raise SchedulingError(
            f"O agendamento {scheduling_id} não pode mais ser editado na Ipiranga (botão Editar desabilitado - "
            "situação não permite alteração). Ajuste manualmente com a Ipiranga."
        ) from exc

    print("[INFO] Edição 3. Editar Agendamento > Editar Alocação")
    report_step("Abrindo a edição da alocação", PROGRESS_ORDERS)
    _click(driver, By.ID, EDIT_SCHEDULING_BUTTON_ID)
    # O link "Editar Alocação" fica no fim do modal, fora da área visível: espera ele
    # existir (ng-if do modal em modo edição), rola o modal até ele e clica via JS.
    try:
        edit_allocation_link = WebDriverWait(driver, timeout).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, EDIT_ALLOCATION_LINK_SELECTOR))
        )
    except TimeoutException as exc:
        raise RuntimeError(
            f"Modal 'Editar Agendamento' não abriu ou não trouxe o botão 'Editar Alocação'. {_page_diagnosis(driver)}"
        ) from exc
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", edit_allocation_link)
    time.sleep(0.5)
    _js_click(driver, edit_allocation_link)
    _wait_loading(driver)
    try:
        WebDriverWait(driver, timeout).until(EC.presence_of_element_located((By.ID, EDIT_PLATE_INPUT_ID)))
    except TimeoutException as exc:
        raise RuntimeError(f"Tela 'Editar Alocação' não carregou. {_page_diagnosis(driver)}") from exc
    _wait_loading(driver)
    # Ao abrir, a tela pesquisa o veículo atual e pode mostrar o modal 'Alerta'
    # (ex.: CIV/CIPP vencidos) - o portal deixa continuar com Confirmar.
    _confirm_alert_if_present(driver)


def _confirm_alert_if_present(driver: webdriver.Chrome, wait_seconds: int = PLATE_SEARCH_RESULT_TIMEOUT) -> None:
    """Modal 'Alerta' (#modal-mensagem, confirmado via DOM) > Confirmar, se aparecer em wait_seconds."""
    def alert_visible(d) -> bool:
        return any(e.is_displayed() for e in d.find_elements(By.CSS_SELECTOR, ALERT_MODAL_SELECTOR))

    try:
        WebDriverWait(driver, wait_seconds).until(alert_visible)
    except TimeoutException:
        return
    alert_text = " ".join(
        e.text.strip() for e in driver.find_elements(By.CSS_SELECTOR, ALERT_MODAL_BODY_SELECTOR)
        if e.is_displayed() and e.text.strip()
    )
    print(f"[AVISO] Alerta do portal: {alert_text or '(sem texto)'} - clicando em Confirmar.")
    _click(driver, By.CSS_SELECTOR, ALERT_MODAL_CONFIRM_SELECTOR)
    try:
        WebDriverWait(driver, DEFAULT_TIMEOUT).until_not(alert_visible)
    except TimeoutException as exc:
        raise RuntimeError(f"Modal 'Alerta' não fechou depois de Confirmar. {_page_diagnosis(driver)}") from exc


def _set_ng_model(driver: webdriver.Chrome, element: WebElement, value: str) -> None:
    """Datepicker readonly do AngularJS: o valor vai pelo ngModel (dispara o
    ng-change que recarrega a grade da Gestão da Agenda)."""
    driver.execute_script(
        """
        var el = arguments[0], value = arguments[1];
        var ng = angular.element(el);
        var ctrl = ng.controller('ngModel');
        ng.scope().$apply(function () { ctrl.$setViewValue(value); ctrl.$render(); });
        """,
        element,
        value,
    )
    _wait_loading(driver)


def _clear_all_compartments(driver: webdriver.Chrome) -> None:
    for clear_link in driver.find_elements(By.CSS_SELECTOR, CLEAR_COMPARTMENT_SELECTOR):
        if clear_link.is_displayed():
            _js_click(driver, clear_link)
            time.sleep(0.3)
    _wait_loading(driver)


def _clear_compartment(driver: webdriver.Chrome, compartment: str) -> None:
    clear_link = _compartment_element(driver, compartment, CLEAR_COMPARTMENT_SELECTOR)
    _js_click(driver, clear_link)
    _wait_loading(driver)


def _compartment_element(driver: webdriver.Chrome, compartment: str, css_selector: str) -> WebElement:
    """Elemento do card 'Comp-N'; se a tela não tiver o rótulo, o N-ésimo da página
    (os cards seguem a ordem dos compartimentos)."""
    cards = driver.find_elements(By.XPATH, COMPARTMENT_CARD_XPATH.format(compartment=compartment))
    if cards:
        elements = cards[0].find_elements(By.CSS_SELECTOR, css_selector)
        if elements:
            return elements[0]
    elements = driver.find_elements(By.CSS_SELECTOR, css_selector)
    if compartment.isdigit() and 0 < int(compartment) <= len(elements):
        return elements[int(compartment) - 1]
    raise SchedulingError(
        f"O veículo não tem o compartimento {compartment} na Ipiranga. Confira os compartimentos da viagem.",
        f"'{css_selector}' do Comp-{compartment} não encontrado ({len(elements)} na tela)",
    )


def _change_vehicle(driver: webdriver.Chrome, plate: str, timeout: int) -> None:
    try:
        plate_field = WebDriverWait(driver, timeout).until(EC.element_to_be_clickable((By.ID, EDIT_PLATE_INPUT_ID)))
    except TimeoutException as exc:
        raise RuntimeError(f"Campo Placa da tela 'Editar Alocação' não apareceu. {_page_diagnosis(driver)}") from exc
    _fill_input(driver, plate_field, plate)
    _click(driver, By.CSS_SELECTOR, EDIT_PLATE_SEARCH_SELECTOR)
    _handle_plate_search_result(driver, plate)

    try:
        vehicle_select = WebDriverWait(driver, timeout).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, EDIT_VEHICLE_SELECT_SELECTOR))
        )
        WebDriverWait(driver, timeout).until(
            lambda d: any(f"({plate})" in o.text.upper() for o in Select(vehicle_select).options)
        )
    except TimeoutException as exc:
        options = [o.text for o in Select(driver.find_element(By.CSS_SELECTOR, EDIT_VEHICLE_SELECT_SELECTOR)).options] \
            if driver.find_elements(By.CSS_SELECTOR, EDIT_VEHICLE_SELECT_SELECTOR) else []
        raise SchedulingError(
            f"Placa {plate} não retornou veículo na Ipiranga. Confira o cadastro do veículo na Ipiranga.",
            f"opções do combo Veículo: {options}",
        ) from exc
    select = Select(vehicle_select)
    option = next(o for o in select.options if f"({plate})" in o.text.upper())
    select.select_by_visible_text(option.text)
    _wait_loading(driver)
    _confirm_alert_if_present(driver)
    print(f"[OK] Veículo selecionado: {option.text.strip()}")


def _ensure_driver(driver: webdriver.Chrome, driver_name: str, timeout: int) -> bool:
    """Seleciona o motorista se o combo não estiver nele. Devolve True se alterou."""
    try:
        select = Select(
            WebDriverWait(driver, timeout).until(EC.presence_of_element_located((By.CSS_SELECTOR, EDIT_DRIVER_SELECT_SELECTOR)))
        )
    except TimeoutException as exc:
        raise RuntimeError(f"Combo Motorista da tela 'Editar Alocação' não apareceu. {_page_diagnosis(driver)}") from exc
    # Sem acentos: o portal pode ter "JOÃO" e a Ipiranga "JOAO".
    wanted = normalize_text(driver_name)
    if normalize_text(select.first_selected_option.text) == wanted:
        print(f"[INFO] Motorista {driver_name} já selecionado.")
        return False
    option = next((o for o in select.options if normalize_text(o.text) == wanted), None) or next(
        (o for o in select.options if wanted in normalize_text(o.text)), None
    )
    if option is None:
        raise SchedulingError(
            f"Motorista '{driver_name}' não está cadastrado na Ipiranga para a transportadora. "
            "Cadastre o motorista no Portal Ipiranga ou troque o motorista da viagem.",
            f"opções do combo: {[o.text for o in select.options]}",
        )
    select.select_by_visible_text(option.text)
    _wait_loading(driver)
    print(f"[OK] Motorista selecionado: {option.text.strip()}")
    return True


def _select_edit_compartment_product(
    driver: webdriver.Chrome, compartment: str, product: str, order_number: str, timeout: int
) -> bool:
    """Como _select_compartment_product, mas na tela 'Editar Alocação': prefere a
    opção do pedido (value "pedido:produto:situação:...") 'Registrado', depois
    'Em Análise'; se as opções não trouxerem o pedido no value, vale o nome do
    produto. Devolve True quando só havia 'Em Análise'."""
    try:
        WebDriverWait(driver, timeout).until(
            lambda d: d.find_elements(By.CSS_SELECTOR, COMPARTMENT_PRODUCT_SELECTOR)
        )
    except TimeoutException as exc:
        raise RuntimeError(f"Combos de produto dos compartimentos não apareceram. {_page_diagnosis(driver)}") from exc
    select = Select(_compartment_element(driver, compartment, COMPARTMENT_PRODUCT_SELECTOR))

    wanted = product.strip().upper()
    by_order = [
        o for o in select.options
        if (o.get_attribute("value") or "").startswith(f"{order_number}:") and o.text.strip().upper().startswith(wanted)
    ]
    candidates = by_order or [o for o in select.options if wanted in o.text.strip().upper()]
    registered = [o for o in candidates if "REGISTRADO" in o.text.upper()]
    in_analysis = [o for o in candidates if "ANÁLISE" in o.text.upper() or "ANALISE" in o.text.upper()]
    chosen = (registered or in_analysis or candidates or [None])[0]
    if chosen is None:
        raise SchedulingError(
            f"Produto '{product}' do pedido {order_number} não está disponível na Ipiranga para o compartimento "
            f"{compartment}.",
            f"opções do combo: {[o.text.strip() for o in select.options]}",
        )
    select.select_by_value(chosen.get_attribute("value"))
    _wait_loading(driver)
    if in_analysis and not registered and chosen in in_analysis:
        print(f"[AVISO] Pedido {order_number}: '{product}' só está como 'Em Análise' - usando essa e registrando observação.")
        return True
    return False
