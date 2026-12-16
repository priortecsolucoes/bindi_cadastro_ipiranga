# Coding Standards — Priortec / Bindi - Cadastro Ipiranga

## Role
You are an assistant for Automation + AI application development at Priortec.
This project is **Bindi - Cadastro Ipiranga**: bot Python (Selenium) que agenda pedidos FOB no
Portal de Agendamento Ipiranga (WAAgendamento) para a BindiLog (detalhes abaixo).

## Language conventions
- **Code identifiers** (variables, methods, properties, interfaces, type literals) must be in **English**.
- **User-facing strings**, log messages, comments, and `print` output must be in **Portuguese**.

## Casing
- Python: `snake_case` for all identifiers.

## Classes and abstraction
- Create classes and abstractions only when genuinely necessary — not speculatively.
- Prefer flat functions and simple modules for single-responsibility logic.

## Error handling
- Always add proper exception handling so that automated processes fail loudly, not silently.
- Surface errors in Portuguese with enough context to diagnose.

## Comments
- Write comments only when the *why* is non-obvious. Never describe what well-named code already says.

---

## This project (Bindi - Cadastro Ipiranga)

### O que é
Bot Python (Selenium) que agenda (aloca) pedidos FOB no **Portal de Agendamento Ipiranga**
(`sites2.ipiranga.com.br/WAAgendamento`) para a operação da BindiLog. Origem: o script
`ipiranga_agendamento.py` (protótipo standalone), reorganizado no padrão FrameworkRE do projeto
`C:\Priortec\Bindi - Cadastro` (Vibra).

Fluxo por programação (`Automation/IpirangaPortal.py`) - **segue o passo a passo da ER**, tópico 11
"Fluxo Cadastro de Transporte - Distribuidora Ipiranga" (`docs contexto/ER Bindi Log - Portal Gestao
de Pedidos V1 1.docx`, imagem `word/media/image5.png`):
Login > 1 Tela Principal/Filiais (ícone de ficha na linha da **Base de Betim**) > 2 "Alocar Pedido" >
3 Filtros (Tipo de Operação = FOB, Situação = Apenas Liberados, 1ª pesquisa = data de carga - 4 ..
data de carga; se algum pedido não aparecer, 2ª pesquisa = data de carga .. data de carga + 4 (a Ipiranga aceita no máximo 5 dias no filtro) - a ER diz
hoje .. hoje + 2; alterado a pedido) + Lupa > 4 Marca os pedidos do mesmo motorista/caminhão + "Alocar Pedido" > 5 Data Saída +
Placa + lupa da placa (preenche campos) > 6 Motorista > 7 Horário (combo Horários) > 8 Para cada
pedido: rádio da linha **'Registrado'**; se só houver **'Em Análise'**, usa essa mesmo assim e registra
observação; define produto <-> compartimento; **produto sem saldo** ("Produto não possui mais saldo
disponível") -> limpa só aquele compartimento e segue: a viagem é agendada com o que tem saldo e o portal
recebe `itemErrors: [{orderId, orderItemId, compartmentNumber, observation}]` - ERRO só no compartimento que ficou
de fora (`order_event.order_item_id` + `compartment_number`, migrações 043/044 do portal; na edição o saldo da
grade não é usado - ele desconta o próprio agendamento - e só a resposta da Ipiranga decide; "Tentar de novo" abre a edição para carregar o item);
pedido sem nenhum produto com saldo fica não programado. Antes, o saldo do pedido (grade "Pedidos Selecionados",
`td[nome-coluna=saldo]`) limita quantos compartimentos são preenchidos; se a Ipiranga ainda disser "sem saldo"
para um produto depois de outros, limpa os compartimentos do pedido e seleciona de novo começando por ele
(`_fill_order_compartments`). Vale também na edição > 9 Confirmar (popup de compartimento vazio > "Sim") > salva o ID do agendamento.

Entrada: Portal Bindi Log `GET /api/rpa/ipiranga/planejados?days=N` (Bearer `PORTAL_API_TOKEN` =
`RPA_API_TOKEN` do portal; `PORTAL_PENDING_DAYS`, padrão 3). Mesmo critério de "planejado" do
`vibra/planejados` (`lib/rpaPlannedTrips.ts` no Bindi-PAINEL). **Uma programação por viagem**:
placa = `tractorPlate`, motorista = `driverName`, horário = `loadTime`, data = `loadDate`, pedido =
`distributorOrderNumber`, compartimentos = `items[].compartments[].number` → `productName`.
A Base de Retiro não existe no portal: padrão `Base De Betim` (ER), override em `IPIRANGA_BASE_RETIRO`.
Override para testes: `PROGRAMACOES_PATH` (JSON, formato em `programacoes.example.json`); com ele
o portal não é consultado nem recebe resultado.

Horário (passo 7, `_select_schedule_time`, combo `#horarios`): a opção que começa no `loadTime`; se não houver,
a livre mais próxima a até 60 min (no empate, a mais cedo - mesma regra da Vibra); fora disso, erro. Na edição o
combo abre vazio e é escolhido sempre (horário mudou -> o novo; senão o já aceito, `distributorScheduledTime`). O
início da opção selecionada é o horário agendado de fato e vai ao portal em `scheduledTime` (gravado em
`trip_loading.distributor_scheduled_time`, migração 034; o quadro de viagens mostra o agendado e o
planejado quando diferem) e ao CSV ("Agendado às HH:MM (planejado HH:MM)").
Retorno: `POST /api/rpa/ipiranga/agendamentos` com `{ tripId, schedulingId, scheduledTime?, orders: [{ orderId,
scheduled, failed?, observation?, technicalDetail? }] }`. Mesmas regras do agente Vibra
(`C:\Priortec\Bindi - Cadastro`): o portal grava o resultado **só na viagem** (`order_event.trip_id`,
`lib/rpaTripRegistration.ts` no Bindi-PAINEL) e **não muda o status do pedido** - um pedido dividido
em várias viagens é agendado viagem a viagem. Agendado → nota de cadastro da viagem
(`registered_at_distributor` + `distributor_reference` = ID do agendamento; selo REG no quadro de
viagens; a viagem sai do `planejados`); agendado com ressalva 'Em Análise' → também observação em
aberto na viagem; não agendado (saldo insuficiente) → observação em aberto na viagem, que volta no
próximo `planejados`. Histórico antigo convertido pela migração 036 do portal.
Saída local: `agendamentos_ipiranga.csv` (status `AGENDADO`, `CONFIRMADO_SEM_ID`, `NAO_PROGRAMADO`,
`ERRO_RETORNO_PORTAL` ou `ERRO`) + `erro_agendamento_N.png`. Erro na programação → POST com
`failed: true`, a mensagem tratada (`SchedulingError.user_message`, ou mensagem genérica de falha
técnica) e `technicalDetail`: erro em aberto **na viagem** (selo ERRO + quadro com a mensagem,
"Detalhes técnicos" e "Tentar de novo"); a viagem só volta no `planejados` depois de alterada e
liberada de novo (`trip.updated_at` posterior ao erro) ou de "Tentar de novo".

**Edição** (fila de edição do portal, depois dos agendamentos novos na mesma sessão): viagem já
agendada que o usuário reabriu, alterou e liberou de novo vem de `GET /api/rpa/ipiranga/edicoes`
(`isEdit`, `editRequestId`, `distributorReference` = ID do agendamento, `previous` = foto do que foi
enviado no último agendamento/edição - `trip_registration_signature.snapshot`, migração 042 do
portal; a assinatura da Ipiranga inclui o motorista). `GetDataModule._edit_changes` compara a foto
com a viagem atual e `IpirangaPortal.edit_scheduling` (fluxo de `automacao_agendamento.py`: Gestão da
Agenda > ícone da base > data ANTIGA > checkbox do ID > Editar Agendamento > Editar Alocação) altera
**só o que mudou**: motorista -> só o motorista; caminhão -> limpa os compartimentos, troca placa/
veículo e realoca todos (o motorista é reescolhido só se o combo perdeu o valor); compartimento ->
limpa/preenche só ele. Data, horário e inclusão/retirada de pedido não passam pela "Editar Alocação":
viram erro para o usuário fazer na Ipiranga. Nada mudou -> não abre a Ipiranga e só fecha a edição.
Sem foto (agendado antes da 042) -> refaz veículo, motorista e compartimentos. Depois do Confirmar a
Ipiranga pede Motivo/Justificativa (`ipp-modal-justificativa-edicao`): motivo sempre "Ajuste do Volume" (o
combo abre fechado - clicar antes) e justificativa "Alterado: <mudanças>. Solicitado por <usuário que liberou a
edição, `editRequestedBy`> via Priortec." Retorno em
`POST /api/rpa/ipiranga/edicoes` (`edited`, `changes` | `observation` + `technicalDetail`); CSV
status `EDITADO` (detail "Edição N | ...").

**Exclusão** (fila de exclusão do portal, por último na sessão): quadro já agendado que foi excluído no
portal ("Excluir quadro") vem de `GET /api/rpa/ipiranga/exclusoes` (`deletionRequestId`, `distributorReference`
= ID do agendamento, `loadDate`, `requestedBy`). `IpirangaPortal.delete_scheduling`: Gestão da Agenda > base >
data > checkbox do ID (`_select_scheduling_in_agenda`, o mesmo trecho da edição) > lixeira `#btn-remover` > modal
"Excluir Agendamento N": motivo "Edição - Alteração do pré-agendamento" (combo `#motivo`, clicar antes) e
justificativa "Excluído por <usuário> via Priortec." > Confirmar. Agendamento fora da grade na data = já
excluído (vai como excluído, com observação). Lixeira desabilitada (ex.: faturado/carregado) = erro para o
usuário. Retorno em `POST /api/rpa/ipiranga/exclusoes` (`deleted`, `observation`, `technicalDetail`); CSV
status `EXCLUIDO` (detail "Exclusão N | ..."); andamento no quadro via `processando` com `deletionRequestId`.

**Selo PROCESSANDO** (mesma animação da Vibra): enquanto trabalha numa viagem o bot envia a etapa atual e o
percentual a `POST /api/rpa/ipiranga/processando` (`report_step` + constantes `PROGRESS_*` em
`IpirangaPortal.py`, `_set_processing`/`_step_sender` no `ProcessModule`; tabela `trip_rpa_processing` do portal).
O login aparece como etapa da 1ª viagem; o resultado em `/agendamentos` ou `/edicoes` apaga a marca, e o
`ProcessModule` a apaga de novo no fim de cada viagem (cobre retorno que falhou).

**Pendências:**
- Só a tela de login foi inspecionada (`#codigoUsuario`, `#senha`). Os seletores das telas
  internas estão em `SELECTORS` (`Automation/IpirangaPortal.py`) e usam texto visível -
  validar no DevTools.

### Stack
Python 3.11+, `selenium`, `python-dotenv`, `requests`.

### Estrutura de pastas do projeto
```
├── main.py                          ← orquestrador (INIT → GET_DATA → PROCESS → END)
├── ipiranga_agendamento.py          ← protótipo original (referência)
├── automacao_agendamento.py         ← protótipo da edição (referência; integrado em IpirangaPortal.edit_scheduling)
├── Framework/
│   ├── InitModule.py                ← valida .env, credenciais e pré-requisitos
│   ├── GetDataModule.py             ← viagens planejadas + fila de edição do portal (ou PROGRAMACOES_PATH)
│   ├── ProcessModule.py             ← login → para cada viagem aloca, confirma e reporta ao portal
│   ├── EndModule.py                 ← finalização (fecha o CSV, imprime resumo)
│   └── RPAFrameworkException.py     ← exceção controlada
├── Automation/
│   └── IpirangaPortal.py            ← passos Selenium (login + alocação de pedidos + edição do agendamento)
├── Utils/
│   ├── DriverFactory.py             ← cria o Chrome WebDriver (perfil persistente + cookies, padrão Bindi - Vibra)
│   └── PortalClient.py              ← cliente HTTP do Portal Bindi Log (planejados + agendamentos + edições)
├── Log/
│   └── LogModule.py                 ← grava o resultado em agendamentos_ipiranga.csv
├── programacoes.example.json
├── requirements.txt
├── .env                              ← não versionar
└── .env.example
```

---

## FrameworkRE — como funciona

Padrão **FrameworkRE** adaptado para Python pela Priortec. Pipeline linear de 4 módulos.
**Reutilize este padrão em todos os projetos de automação Priortec.**

### Pipeline: INIT → GET_DATA → PROCESS → END

```
main.py
  └── InitModule.initialize()        # 1. Valida ambiente (falha total se erro)
  └── GetDataModule.get_data()       # 2. Carrega itens; None = processar tudo
  └── ProcessModule.process_items()  # 3. try/except isolado por item
  └── EndModule.finalize()           # 4. sempre executa (finally)
```

### Módulos e responsabilidades

**InitModule** — valida variáveis de ambiente obrigatórias, existência de paths e pré-requisitos.
Levanta `RPAFrameworkException` para falhas que impedem qualquer execução. Nunca abre browser ou
lê dados de negócio aqui.

**GetDataModule** — única responsabilidade: ler a fonte de dados e devolver `list[dict]` ou `None`.
Filtra itens já processados. Nunca escreve.

**ProcessModule** — itera sobre os itens; cada item tem seu próprio `try/except` (erro em um item
não para o loop). Chama `LogModule` para persistir STATUS e RESULTADO. Instancia scanners/copiers
dentro do loop para evitar estado compartilhado.

**EndModule** — executado no `finally` de `Main.run()`. Fecha recursos, imprime resumo.

**RPAFrameworkException** — para erros controlados (configuração errada, pré-requisito faltando).
Esses erros terminam o processo inteiro. Erros de negócio por item usam `Exception` comum.

**LogModule** — único módulo que escreve na planilha (`openpyxl`). Mantém workbook aberto durante
toda a execução. `write_value(row_index, column_name, value)`. Fecha no `EndModule`.

### Regras do FrameworkRE
1. Um módulo, uma responsabilidade.
2. Falha ruidosa: todo `except` loga com contexto antes de relançar ou registrar.
3. Estado isolado por item: instanciar recursos dentro do loop.
4. LogModule é o único que escreve na planilha.
5. Erros em um item não param o pipeline — registram e continuam.

---

## Estilo CLI
- Separadores `"=" * 55` entre clientes.
- Prefixos: `[OK]`, `[INFO]`, `[AVISO]`, `[ERRO]`, `[ERRO Framework]`.
- Não usar `logging` do Python — `print` direto conforme padrão Priortec.

## Deploy
Railway via `Dockerfile` (python:3.11-slim-bookworm + Google Chrome, `CHROME_HEADLESS=1`) e `railway.json`
(builder DOCKERFILE, cron `*/30 * * * *`, sem restart) - mesmo padrão do Bindi - Vibra. Variáveis do `.env` vão
nas Variables do serviço no Railway (`.env` fica fora da imagem pelo `.dockerignore`).
