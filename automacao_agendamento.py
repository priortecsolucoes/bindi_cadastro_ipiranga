"""
Automação do Agendamento de Operações (Ipiranga - WAAgendamento) com Selenium.

Fluxo:
  Gestão da Agenda > ícone de lista da "Base De Betim" > data de carregamento (Bindi Log)
  > checkbox da linha cujo ID = número da programação (painel) > Editar Agendamento
  > Editar Alocação > limpar compartimentos (X) > nova placa + lupa > veículo
  > motorista > produto de cada compartimento.

Requisitos:  pip install selenium
"""

import time
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait, Select
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException

BASE_URL = "https://sites2.ipiranga.com.br/WAAgendamento/"
NOME_FILIAL = "Base De Betim"
TIMEOUT = 30

LOADING_XPATH = "//*[contains(text(),'Aguarde alguns instantes')]"


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------
def esperar_loading(driver, timeout=TIMEOUT):
    """Espera o overlay 'Aguarde alguns instantes...' sumir."""
    time.sleep(0.5)
    try:
        WebDriverWait(driver, timeout).until(
            EC.invisibility_of_element_located((By.XPATH, LOADING_XPATH))
        )
    except TimeoutException:
        pass


def clicar(driver, by, seletor, timeout=TIMEOUT):
    el = WebDriverWait(driver, timeout).until(EC.element_to_be_clickable((by, seletor)))
    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
    try:
        el.click()
    except Exception:
        driver.execute_script("arguments[0].click();", el)
    esperar_loading(driver)
    return el


def setar_ng_model(driver, elemento, valor):
    """Define o valor de um input AngularJS (ex.: datepicker readonly) e dispara o ng-change."""
    driver.execute_script(
        """
        var el = arguments[0], v = arguments[1];
        var ng = angular.element(el);
        var ctrl = ng.controller('ngModel');
        ng.scope().$apply(function () { ctrl.$setViewValue(v); ctrl.$render(); });
        """,
        elemento, valor,
    )
    esperar_loading(driver)


def selecionar_por_texto_parcial(select_el, texto):
    """Seleciona a opção cujo texto contém `texto` (sem diferenciar maiúsculas)."""
    sel = Select(select_el)
    alvo = texto.strip().upper()
    for opt in sel.options:
        if alvo in opt.text.strip().upper():
            sel.select_by_visible_text(opt.text)
            return opt.text
    opcoes = [o.text for o in sel.options]
    raise ValueError(f"Opção '{texto}' não encontrada. Disponíveis: {opcoes}")


# ----------------------------------------------------------------------------
# Passos do fluxo
# ----------------------------------------------------------------------------
def abrir_filial(driver):
    clicar(driver, By.XPATH, "//a[.//span[normalize-space()='Gestão da Agenda']]")
    xp = (f"//tr[.//td[normalize-space()='{NOME_FILIAL}']]"
          "//span[contains(@class,'ico-doc-text-option')]")
    clicar(driver, By.XPATH, xp)
    WebDriverWait(driver, TIMEOUT).until(EC.presence_of_element_located((By.ID, "data")))


def selecionar_data(driver, data_carregamento):
    """data_carregamento no formato dd/mm/aaaa."""
    campo = WebDriverWait(driver, TIMEOUT).until(EC.presence_of_element_located((By.ID, "data")))
    if campo.get_attribute("value") != data_carregamento:
        setar_ng_model(driver, campo, data_carregamento)
    WebDriverWait(driver, TIMEOUT).until(
        lambda d: d.find_element(By.ID, "data").get_attribute("value") == data_carregamento
    )


def marcar_programacao(driver, id_programacao):
    # Coluna 2 da grade = ID do agendamento
    xp = (f"//tr[td[2][normalize-space()='{id_programacao}']]"
          "//input[@name='check-option']")
    cb = WebDriverWait(driver, TIMEOUT).until(EC.presence_of_element_located((By.XPATH, xp)))
    if not cb.is_selected():
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", cb)
        cb.click()
    # Botão lápis só habilita quando o agendamento é editável (ex.: 'Agendamento Liberado')
    WebDriverWait(driver, 10).until(
        lambda d: "disabled" not in d.find_element(By.ID, "btn-editar").get_attribute("class")
    )


def abrir_edicao_alocacao(driver):
    clicar(driver, By.ID, "btn-editar")
    # Aguarda o modal "Editar Agendamento"
    WebDriverWait(driver, TIMEOUT).until(
        EC.visibility_of_element_located((By.CSS_SELECTOR, ".modal-agendamento"))
    )
    clicar(driver, By.CSS_SELECTOR, "a[ng-click='vm.modal.editarAlocacao()']")
    # Página "Editar Alocação"
    WebDriverWait(driver, TIMEOUT).until(
        EC.presence_of_element_located((By.ID, "filtroPlaca"))
    )
    esperar_loading(driver)


def limpar_compartimentos(driver):
    xs = driver.find_elements(By.CSS_SELECTOR, "a[ng-click='vm.limparCompartimento(compartimento)']")
    for x in xs:
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", x)
        driver.execute_script("arguments[0].click();", x)
        time.sleep(0.3)
    esperar_loading(driver)


def trocar_placa(driver, placa):
    campo = WebDriverWait(driver, TIMEOUT).until(EC.element_to_be_clickable((By.ID, "filtroPlaca")))
    campo.clear()
    campo.send_keys(placa)
    clicar(driver, By.CSS_SELECTOR, "a[ng-click='vm.pesquisarPlaca()']")

    # Seleciona o veículo retornado pela lupa (ex.: "MGTEL6B20.000 (TEL6B20) ATIVO")
    sel_veic = WebDriverWait(driver, TIMEOUT).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "select[ng-model='vm.veiculo']"))
    )
    WebDriverWait(driver, TIMEOUT).until(
        lambda d: any(placa.upper() in o.text.upper() for o in Select(sel_veic).options)
    )
    selecionar_por_texto_parcial(sel_veic, f"({placa})")
    esperar_loading(driver)


def selecionar_motorista(driver, motorista):
    sel = WebDriverWait(driver, TIMEOUT).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "select[ng-model='vm.alocacao.motorista']"))
    )
    selecionar_por_texto_parcial(sel, motorista)


def selecionar_produtos(driver, produtos):
    """
    produtos: lista na ordem dos compartimentos (Comp-1, Comp-2, ...).
    Use None para deixar um compartimento vazio.
    Ex.: ["ORIGINAL GASOLINA", "ORIGINAL GASOLINA", "ORIGINAL ETANOL", None]
    """
    selects = WebDriverWait(driver, TIMEOUT).until(
        lambda d: d.find_elements(By.CSS_SELECTOR, "select[ng-model='compartimento.grupoProduto']")
    )
    if len(produtos) > len(selects):
        raise ValueError(f"Programação tem {len(produtos)} produtos, veículo tem {len(selects)} compartimentos.")
    for i, produto in enumerate(produtos):
        if not produto:
            continue
        sel = driver.find_elements(By.CSS_SELECTOR, "select[ng-model='compartimento.grupoProduto']")[i]
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", sel)
        escolhido = selecionar_por_texto_parcial(sel, produto)
        print(f"Compartimento {i + 1}: {escolhido}")
        esperar_loading(driver)


# ----------------------------------------------------------------------------
# Execução
# ----------------------------------------------------------------------------
def executar(driver, programacao, confirmar=False):
    abrir_filial(driver)
    selecionar_data(driver, programacao["data_carregamento"])
    marcar_programacao(driver, programacao["id_programacao"])
    abrir_edicao_alocacao(driver)
    limpar_compartimentos(driver)
    trocar_placa(driver, programacao["placa"])
    selecionar_motorista(driver, programacao["motorista"])
    selecionar_produtos(driver, programacao["produtos"])

    if confirmar:
        clicar(driver, By.CSS_SELECTOR, "a[ng-click='vm.confirmar()']")
    else:
        print("Pronto. Revise a tela e clique em 'Confirmar' manualmente.")


if __name__ == "__main__":
    # Dados vindos do Bindi Log / painel
    programacao = {
        "data_carregamento": "27/11/2026",   # portal Bindi Log
        "id_programacao": "8245034",         # número da programação (painel)
        "placa": "TEL6B20",
        "motorista": "CARLOS ALBERTO GOMES DA CRUZ",
        "produtos": ["ORIGINAL GASOLINA", "ORIGINAL GASOLINA", "ORIGINAL ETANOL", "IPIMAX GASOLINA ADITIVADA"],
    }

    options = webdriver.ChromeOptions()
    # Reaproveita um perfil já logado (feche o Chrome desse perfil antes de rodar):
    # options.add_argument(r"--user-data-dir=C:\selenium\perfil-ipiranga")
    # Ou conecte num Chrome aberto com --remote-debugging-port=9222:
    # options.add_experimental_option("debuggerAddress", "127.0.0.1:9222")

    driver = webdriver.Chrome(options=options)
    driver.maximize_window()
    driver.get(BASE_URL)
    input("Faça login (se necessário) e pressione ENTER para continuar...")

    try:
        executar(driver, programacao, confirmar=False)
    except Exception as e:
        driver.save_screenshot("erro_agendamento.png")
        raise
