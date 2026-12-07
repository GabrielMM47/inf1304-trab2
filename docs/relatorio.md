# Relatório — Sebo na Nuvem

**INF1304 Distribuição e Concorrência — Trabalho 2 (2026/2)**

| | |
|---|---|
| **Integrantes** | Eduardo Eugênio de Souza (2310822)<br>Gabriel Augusto Gedey (2210508)<br>Gabriel Martins Mendes (2311271) |
| **Repositório** | https://github.com/GabrielMM47/inf1304-trab2 |
| **Conta da AWS Academy** | _[informada no EaD]_ — curso *AWS Academy Learner Lab*, região `us-east-1`, stack CloudFormation `sebo` |
| **Site (comprador)** | http://sebo-sitebucket-lbglz57ve9go.s3-website-us-east-1.amazonaws.com/comprador.html |
| **Site (funcionário)** | http://sebo-sitebucket-lbglz57ve9go.s3-website-us-east-1.amazonaws.com/funcionario.html |
| **API** | https://iy0045ok83.execute-api.us-east-1.amazonaws.com |

---

## 1. O que foi implementado

Uma aplicação para um sebo, totalmente *serverless* na AWS. O cliente informa, numa página web, o livro em que tem interesse:

- **Se houver exemplar disponível**, o exemplar fica **reservado** para ele por um prazo e ele recebe um e-mail para comparecer à livraria e efetivar a compra.
- **Se não houver**, ele entra numa **fila de espera daquele livro, por ordem de chegada**, e recebe um e-mail com sua posição. Quando um exemplar chegar (ou a reserva de alguém expirar), o **primeiro da fila** recebe a reserva e o e-mail.
- **Se o cliente não comprar dentro do prazo**, a reserva expira, ele é avisado por e-mail e o exemplar passa automaticamente para o próximo da fila.

O funcionário usa outra página para cadastrar livros, registrar a chegada de exemplares, ver as reservas ativas e confirmar a venda no balcão. Livros, interesses (fila e reservas) e vendas ficam no banco para controle de estoque e de vendas.

**Requisitos do enunciado:**

| Requisito | Como foi atendido |
|---|---|
| Pelo menos três funções Lambda | **Seis** Lambdas, cada uma com uma responsabilidade (seção 3.1) |
| Pelo menos uma tabela em banco de dados | **Três** tabelas no DynamoDB: `Livros`, `Interesses`, `Vendas` |
| Envio de e-mail | Amazon SNS (protocolo e-mail), com filtro por cliente |
| Interface com usuário | Duas páginas web (comprador e funcionário) hospedadas no S3 |
| Cliente já inscrito no tópico | Inscrição feita pelo console da AWS (ou pelo script `scripts/inscrever_cliente.sh`) |

## 2. Diagrama em blocos

```mermaid
flowchart LR
    subgraph Usuarios["Usuários"]
        C["Comprador<br/>(navegador)"]
        F["Funcionário<br/>(navegador)"]
    end

    S3["S3<br/>site estático<br/>comprador.html / funcionario.html"]
    API["API Gateway<br/>(HTTP API)"]

    subgraph Lambdas["AWS Lambda (Python 3.12, papel LabRole)"]
        L1["listar_livros"]
        L2["gerenciar_estoque"]
        L3["registrar_interesse"]
        L4["registrar_venda"]
        L5["alocar_reservas"]
        L6["expirar_reservas"]
    end

    subgraph DDB["DynamoDB"]
        TL[("Livros<br/>+ Stream")]
        TI[("Interesses<br/>+ GSI status-expiraEm")]
        TV[("Vendas")]
    end

    EB["EventBridge<br/>rate(1 minute)"]
    SNS["SNS<br/>tópico sebo-notificacoes<br/>(filtro por e-mail)"]
    MAIL["E-mail do cliente"]

    C -- carrega páginas --> S3
    F -- carrega páginas --> S3
    C -- "GET /livros, POST /interesses" --> API
    F -- "POST /livros, POST /livros/{id}/chegada,<br/>GET /reservas, POST /vendas" --> API

    API --> L1 & L2 & L3 & L4
    L1 --> TL
    L2 --> TL
    L3 --> TL & TI
    L4 --> TL & TI & TV

    TL -- "Stream: disponível aumentou" --> L5
    L5 --> TL & TI
    EB --> L6
    L6 --> TL & TI

    L3 & L5 & L6 -- publica --> SNS
    SNS --> MAIL
```

## 3. Componentes

### 3.1 Funções Lambda

| Função | Disparada por | Responsabilidade |
|---|---|---|
| `listar_livros` | `GET /livros` | Catálogo com quantidade total e disponível |
| `gerenciar_estoque` | `POST /livros`, `POST /livros/{id}/chegada` | Cadastro de livro; chegada de N exemplares (incremento atômico) |
| `registrar_interesse` | `POST /interesses` | Coloca o cliente no fim da fila do livro e tenta alocar imediatamente |
| `alocar_reservas` | **DynamoDB Stream** da tabela `Livros` | Quando o número de exemplares disponíveis aumenta (chegada ou expiração), reserva para os primeiros da fila e envia os e-mails |
| `expirar_reservas` | **EventBridge**, a cada 1 minuto | Expira reservas vencidas, devolve o exemplar e avisa o cliente |
| `registrar_venda` | `GET /reservas`, `POST /vendas` | Lista reservas ativas; confirma a venda de uma reserva |

As Lambdas são finas: traduzem o evento (HTTP, Stream ou agendamento) em chamadas ao pacote `sebo/`, onde está a lógica de negócio. Isso permitiu testar toda a lógica localmente.

### 3.2 Modelo de dados (DynamoDB, sob demanda)

| Tabela | Chave | Atributos principais |
|---|---|---|
| `Livros` | `livroId` | `titulo`, `autor`, `preco`, `quantidade` (exemplares na loja), `disponivel` (não reservados). Stream habilitado. |
| `Interesses` | `livroId` + `ordem` (`<timestamp>#<uuid>`) | `email`, `status` ∈ {`PENDENTE`, `RESERVADO`, `VENDIDO`, `EXPIRADO`}, `criadoEm`, `reservadoEm`, `expiraEm`. A ordenação de `ordem` dá a fila por ordem de chegada. Índice secundário `status-expiraEm` para achar reservas vencidas sem varrer a tabela. |
| `Vendas` | `vendaId` | `livroId`, `email`, `preco`, `data`, `ordemInteresse` |

Ciclo de vida de um interesse:

```mermaid
stateDiagram-v2
    [*] --> PENDENTE: registrar interesse
    PENDENTE --> RESERVADO: exemplar disponível e é o 1º da fila
    RESERVADO --> VENDIDO: funcionário confirma a venda (dentro do prazo)
    RESERVADO --> EXPIRADO: prazo vencido
    VENDIDO --> [*]
    EXPIRADO --> [*]
```

### 3.3 E-mail (SNS)

Um único tópico, `sebo-notificacoes`. Como um tópico SNS entrega cada mensagem a **todos** os inscritos, cada inscrição de cliente usa uma ***filter policy*** `{"email": ["cliente@exemplo.com"]}`, e as Lambdas publicam com o atributo de mensagem `email`. Assim, cada cliente recebe só as próprias mensagens. Os e-mails são normalizados (minúsculas, sem espaços) antes de gravar e de publicar, para o filtro sempre casar.

Mensagens enviadas: **Reserva confirmada** (com o horário limite), **Você está na fila** (com a posição) e **Reserva expirada**.

### 3.4 Infraestrutura

Toda a infraestrutura está descrita em um template CloudFormation (`infra/template.yaml`) e é criada com um comando (`./deploy.sh`). Todas as Lambdas usam o papel `LabRole`, já existente no Learner Lab (que não permite criar papéis IAM). Cada Lambda tem concorrência reservada, para respeitar o limite de 10 Lambdas simultâneas do Learner Lab (seção 9).

## 4. Concorrência e consistência

Esta é a parte central do trabalho. Várias Lambdas podem executar ao mesmo tempo sobre o mesmo livro: dois clientes pedindo o último exemplar no mesmo instante, o Stream alocando enquanto um cliente registra interesse, a varredura expirando uma reserva enquanto o funcionário tenta vendê-la. Nenhuma delas usa *locks*; a correção vem de **escritas condicionais e transações do DynamoDB** (`TransactWriteItems`), que são atômicas (tudo ou nada).

| Operação | Transação (todas as escritas ou nenhuma) |
|---|---|
| **Reservar** (único caminho para `RESERVADO`) | `Livros.disponivel -= 1` **se** `disponivel > 0` **e** `Interesse.status = RESERVADO` **se** `status = PENDENTE` |
| **Expirar** | `Interesse.status = EXPIRADO` **se** `status = RESERVADO e expiraEm < agora` **e** `Livros.disponivel += 1` |
| **Vender** | `Interesse.status = VENDIDO` **se** `status = RESERVADO e expiraEm > agora` **e** `Livros.quantidade -= 1` **e** inserir em `Vendas` |

Consequências:

- **Dois clientes nunca recebem o mesmo exemplar.** Se duas execuções leem `disponivel = 1` e tentam reservar, a primeira transação passa e a segunda falha na condição `disponivel > 0`; a perdedora relê o estado e para. O estoque nunca fica negativo.
- **A fila é respeitada.** Um interesse novo sempre entra como `PENDENTE` no fim da fila; só a rotina de alocação cria reservas, e sempre para o `PENDENTE` mais antigo. Quem chegou depois não passa na frente, mesmo que chegue no exato momento em que um exemplar é devolvido.
- **Não há venda de reserva vencida.** A condição `expiraEm > agora` recusa a venda mesmo que a varredura de expiração ainda não tenha rodado.
- **A alocação é idempotente.** O Stream pode entregar o mesmo evento mais de uma vez, ou duas alocações podem rodar juntas; como cada reserva depende das condições acima, repetir não causa efeito duplicado.
- **Desacoplamento pelo Stream.** Chegada de exemplares e expiração só mexem no estoque; a alocação para a fila acontece de forma assíncrona, disparada pela mudança na tabela `Livros`.

## 5. Diagramas UML de sequência

### 5.1 Interesse em livro com exemplar disponível

```mermaid
sequenceDiagram
    actor Cliente
    participant Site as Site (S3)
    participant API as API Gateway
    participant RI as Lambda registrar_interesse
    participant DB as DynamoDB
    participant SNS as SNS
    Cliente->>Site: escolhe o livro e informa o e-mail
    Site->>API: POST /interesses {livroId, email}
    API->>RI: invoca
    RI->>DB: lê livro e verifica interesse duplicado
    RI->>DB: grava Interesse PENDENTE (fim da fila)
    RI->>DB: TransactWriteItems: disponivel-1 (se >0) e PENDENTE→RESERVADO
    DB-->>RI: sucesso
    RI->>SNS: publica "Reserva confirmada" (atributo email)
    SNS-->>Cliente: e-mail: compareça à livraria até HH:MM
    RI-->>API: 201 {status: RESERVADO, expiraEm}
    API-->>Site: resposta
    Site-->>Cliente: "Reservado até HH:MM"
```

### 5.2 Interesse sem estoque → chegada do livro → reserva

```mermaid
sequenceDiagram
    actor Cliente
    actor Funcionario as Funcionário
    participant API as API Gateway
    participant RI as Lambda registrar_interesse
    participant GE as Lambda gerenciar_estoque
    participant DB as DynamoDB
    participant AR as Lambda alocar_reservas
    participant SNS as SNS
    Cliente->>API: POST /interesses
    API->>RI: invoca
    RI->>DB: grava Interesse PENDENTE
    RI->>DB: tenta alocar: disponivel = 0, nada a reservar
    RI->>SNS: publica "Você está na fila (posição N)"
    SNS-->>Cliente: e-mail com a posição
    RI-->>Cliente: 201 {status: PENDENTE, posicaoFila: N}
    Note over Cliente,SNS: dias depois...
    Funcionario->>API: POST /livros/{id}/chegada {quantidade}
    API->>GE: invoca
    GE->>DB: quantidade += n, disponivel += n (atômico)
    GE-->>Funcionario: 200
    DB-)AR: Stream: disponivel aumentou
    loop enquanto houver exemplar e fila
        AR->>DB: lê o PENDENTE mais antigo
        AR->>DB: TransactWriteItems: disponivel-1 e PENDENTE→RESERVADO
        AR->>SNS: publica "Reserva confirmada"
        SNS-->>Cliente: e-mail: compareça à livraria
    end
```

### 5.3 Reserva não retirada → expiração → próximo da fila

```mermaid
sequenceDiagram
    participant EB as EventBridge (1 min)
    participant ER as Lambda expirar_reservas
    participant DB as DynamoDB
    participant AR as Lambda alocar_reservas
    participant SNS as SNS
    actor Ana as Ana (reservou e não veio)
    actor Bruno as Bruno (1º da fila)
    EB->>ER: dispara
    ER->>DB: consulta índice status-expiraEm: RESERVADO e expiraEm < agora
    ER->>DB: TransactWriteItems: RESERVADO→EXPIRADO e disponivel+1
    ER->>SNS: publica "Reserva expirada" (Ana)
    SNS-->>Ana: e-mail: a reserva passou para o próximo
    DB-)AR: Stream: disponivel aumentou
    AR->>DB: TransactWriteItems: disponivel-1 e Bruno PENDENTE→RESERVADO
    AR->>SNS: publica "Reserva confirmada" (Bruno)
    SNS-->>Bruno: e-mail: compareça à livraria
```

### 5.4 Venda no balcão

```mermaid
sequenceDiagram
    actor Funcionario as Funcionário
    participant API as API Gateway
    participant RV as Lambda registrar_venda
    participant DB as DynamoDB
    Funcionario->>API: GET /reservas?livroId=...
    API->>RV: invoca
    RV->>DB: consulta reservas RESERVADO do livro
    RV-->>Funcionario: lista de reservas ativas
    Funcionario->>API: POST /vendas {livroId, ordem}
    API->>RV: invoca
    RV->>DB: TransactWriteItems: RESERVADO→VENDIDO (se no prazo), quantidade-1, insere Venda
    alt reserva ainda ativa
        DB-->>RV: sucesso
        RV-->>Funcionario: 201 {vendaId}
    else reserva expirada ou já vendida
        DB-->>RV: condição falhou
        RV-->>Funcionario: 409 "reserva não está mais ativa"
    end
```

## 6. Instalação

Resumo; o passo a passo completo está no [README](../README.md).

1. No curso *AWS Academy Learner Lab*: **Start Lab**, esperar o indicador ficar verde, copiar as credenciais de **AWS Details → AWS CLI** para `~/.aws/credentials` (ou usar o **CloudShell** do console).
2. Clonar o repositório e executar `./deploy.sh`. O script empacota o código das Lambdas, envia ao S3, cria/atualiza a stack CloudFormation `sebo`, gera a configuração do site com a URL da API e publica as páginas. Ao final, imprime as URLs do site, da API e o ARN do tópico.
3. Opcional: `./scripts/popular.sh` cadastra 5 livros de exemplo.
4. Inscrever os clientes no tópico `sebo-notificacoes` (console do SNS, protocolo e-mail, com a filter policy do próprio e-mail) e confirmar pelo link recebido. Alternativa: `./scripts/inscrever_cliente.sh <email>`.

Para remover tudo: `./destroy.sh`. Para deixar a aplicação implantada sem nada executando sozinho: `./scripts/pausar.sh` (e `./scripts/retomar.sh` antes de usar).

## 7. Operação

- **Comprador** (`comprador.html`): vê o catálogo, informa o e-mail e clica em **Tenho interesse**. A página mostra "Reservado até HH:MM" ou a posição na fila; o e-mail correspondente chega em seguida.
- **Funcionário** (`funcionario.html`): cadastra livros, registra a chegada de exemplares (o que dispara a reserva para a fila), lista as reservas ativas de um livro e confirma a venda.
- **Prazo de reserva:** 2 minutos por padrão, para a demonstração. Para um valor realista: `PRAZO_RESERVA_MINUTOS=2880 ./deploy.sh` (48 h) ou pelo parâmetro `PrazoReservaMinutos` da stack no console do CloudFormation.

## 8. Testes e resultados

### 8.1 Testes automatizados locais

O desenvolvimento seguiu TDD (teste falhando → código → refatoração), com DynamoDB e SNS simulados pela biblioteca `moto`. **107 testes passando**, cobrindo: reserva transacional (inclusive com estado obsoleto, simulando duas execuções concorrentes), alocação por ordem de chegada, quem chega depois não fura a fila, expiração, venda de reserva vencida ainda não varrida (recusada), venda duplicada (recusada), validação de entradas da API, serialização, handlers do Stream e do agendamento, e o template CloudFormation (validado com `cfn-lint`, uso do `LabRole`, ausência de recursos IAM, rotas da API, site e varredura opcionais, concorrência reservada somando menos de 10), o `deploy.sh` (executado com um `aws` falso, sem acessar a AWS) e a trava do teste de concorrência.

### 8.2 Teste de ponta a ponta na AWS (`scripts/teste_e2e.py`)

Executado contra a stack implantada na conta da AWS Academy, em 18/11 e novamente em 01/12 (na conta usada após a desativação, seção 9), com o mesmo resultado. Para conferir os e-mails sem depender de uma caixa de entrada, o script inscreve no tópico duas filas SQS temporárias: uma sem filtro (recebe tudo) e outra com a filter policy de um cliente.

| Verificação | Resultado |
|---|---|
| Cadastrar livro com 1 exemplar | OK |
| Ana registra interesse com estoque → `RESERVADO` | OK |
| Ana recebe "Reserva confirmada" | OK |
| Bruno sem estoque → `PENDENTE`, posição 1 | OK |
| Bruno recebe "Você está na fila" | OK |
| Caio sem estoque → `PENDENTE`, posição 2 | OK |
| Interesse duplicado do Bruno → 409 | OK |
| Chegada de 1 exemplar | OK |
| Stream reserva para o Bruno (1º da fila) e envia e-mail | OK |
| Caio continua na fila (não furou) | OK |
| Venda da reserva ativa do Bruno → 201 | OK |
| Segunda venda da mesma reserva → 409 | OK |
| Ana (não compareceu) recebe "Reserva expirada" | OK |
| Exemplar devolvido passa para o Caio (próximo da fila) | OK |
| Estoque final: quantidade 1, disponível 0 | OK |
| Filtro SNS: a caixa da Ana só recebeu mensagens da Ana | OK |

**16/16 verificações OK.**

### 8.3 Teste de concorrência na AWS (`scripts/teste_concorrencia.py`)

Requisições disparadas simultaneamente (sincronizadas por uma barreira) contra a API real:

| Data | Cenário | `RESERVADO` | `PENDENTE` | Erros | Estoque final |
|---|---|---|---|---|---|
| 18/11 | 20 clientes, 1 exemplar | **1** | 19 | 0 | quantidade 1, disponível 0 |
| 18/11 | 30 clientes, 3 exemplares | **3** | 27 | 0 | quantidade 3, disponível 0 |
| 01/12 | 4 clientes, 1 exemplar | **1** | 3 | 0 | quantidade 1, disponível 0 |

Nenhum exemplar foi reservado duas vezes e o estoque disponível nunca ficou negativo. No teste de 01/12, a reserva ficou com o pedido mais antigo pela `ordem`, e o CloudWatch registrou 4 execuções simultâneas de `registrar_interesse` (as 4 de fato concorrentes), no máximo 5 na conta inteira, sem *throttling* e sem erros.

Os testes de 18/11, com 20 e 30 pedidos simultâneos, são a causa mais provável da desativação das contas do Learner Lab (seção 9). Por isso o script agora recusa mais de 4 pedidos simultâneos.

## 9. Desativação das contas do Learner Lab

**O que aconteceu.** Em 18/11, o sistema foi implantado na conta de um integrante e passou nos testes da seção 8 (ponta a ponta e concorrência com 20 e 30 pedidos). Cerca de 1 hora depois, a conta foi desativada ("AWS account deactivated"), as credenciais foram canceladas e, pouco depois, os recursos foram apagados. A mesma sequência, implantação e testes, desativou também a conta de um segundo integrante.

**Causa mais provável.** O Readme do Learner Lab diz: *"AWS Lambda: A maximum of 10 concurrent running Lambda execution environment instances are permitted"*, e avisa que *"Any attempt to exceed a service limit, may result in immediate deactivation of the AWS account"*. O teste de concorrência disparava 20 e 30 pedidos simultâneos, o que coloca de 20 a 30 instâncias da Lambda `registrar_interesse` rodando ao mesmo tempo, acima de 10. A AWS em si não impede isso (o limite técnico da conta é 400); quem fiscaliza é o monitor do laboratório, que desativa a conta. As duas contas desativadas executaram esse teste.

**Como investigamos.** Numa terceira conta, implantamos o sistema em etapas, da parte menos suspeita para a mais suspeita, e observamos a conta por pelo menos 1 hora depois de cada etapa:

| Etapa (01/12) | O que foi acrescentado | Resultado |
|---|---|---|
| 0 | Nada: inventário da conta, só leitura | Conta limpa; limite de 10 encontrado no Readme |
| 1 | Núcleo pelo CloudFormation: DynamoDB, Lambdas, API Gateway e SNS, sem site e com a varredura desligada | Conta ativa por mais de 2 h |
| 2 | Varredura de expiração (EventBridge a cada minuto) | Conta ativa; expiração funcionando |
| 3 | Site público no S3 e teste de ponta a ponta | 16/16 OK; conta ativa |
| 4 | Teste de concorrência com 4 pedidos simultâneos | 1 reservado, 3 na fila; conta ativa |

Para separar as etapas, o site público e a varredura passaram a ser opcionais no template (parâmetros `CriarSite` e `VarreduraAtiva`, ou variáveis `SITE` e `VARREDURA` do `deploy.sh`). O padrão mantém o comportamento original.

Tudo o que existia nas contas desativadas funcionou na terceira conta, menos a rajada de 20 a 30 pedidos, que não repetimos de propósito. Por isso a consideramos a **causa mais provável**: ela viola a regra do Readme e foi a única coisa que sobrou na eliminação. Não é uma causa comprovada, porque o monitor do laboratório não pode ser consultado. A terceira conta continuou ativa e com o sistema funcionando nos dias seguintes (conferida em 07/12).

**Proteção adotada.** Mudamos o mínimo necessário, sem tocar na lógica das Lambdas:

- **Concorrência reservada** em cada Lambda (`ReservedConcurrentExecutions`): 4 para `registrar_interesse` e 1 para cada uma das outras cinco, somando 9, abaixo do limite de 10. Mesmo com muitos acessos ao mesmo tempo, as Lambdas do sistema nunca passam de 9 execuções simultâneas: o excesso é recusado (*throttling*) em vez de abrir novas instâncias.
- **Trava no teste de concorrência:** `scripts/teste_concorrencia.py` recusa mais de 4 pedidos simultâneos antes de enviar qualquer um.

## 10. O que funcionou e o que não funcionou

### Funcionou

- Todo o fluxo pedido no enunciado: interesse com estoque → e-mail para comparecer à livraria; interesse sem estoque → aviso por e-mail quando o item chega.
- Reserva com prazo, fila por ordem de chegada, expiração automática e passagem ao próximo da fila.
- Controle de concorrência sem *locks*, comprovado localmente e na AWS (seção 8).
- E-mail direcionado por cliente com filter policy do SNS (comprovado pela fila filtrada no teste de ponta a ponta).
- **E-mail em caixa de entrada real** (07/12): um endereço inscrito no tópico registrou interesse pelo site e recebeu, na caixa de entrada, o e-mail de reserva confirmada e, cerca de 1 minuto depois do prazo, o de reserva expirada:

  ![E-mail "Reserva confirmada"](img/email-reserva-confirmada.png)

  ![E-mail "Reserva expirada"](img/email-reserva-expirada.png)
- Implantação e remoção completas com um comando cada, na conta do Learner Lab.

### Não funcionou / pendências

- **Contas do Learner Lab desativadas:** os testes de concorrência com 20 e 30 pedidos simultâneos passaram do limite de 10 Lambdas do laboratório, e duas contas foram desativadas. A causa mais provável, a investigação e a proteção adotada estão na seção 9. Desde então o sistema roda sem problemas numa terceira conta.

### Limitações conhecidas

- **Sem autenticação:** a página do funcionário não tem senha; o cliente se identifica só pelo e-mail.
- **Interesse duplicado não é transacional:** dois pedidos idênticos do mesmo e-mail enviados exatamente ao mesmo tempo podem ambos entrar na fila (a verificação e a gravação não são atômicas). Não afeta a correção das reservas, só pode gerar uma entrada repetida na fila.
- **E-mail perdido se o SNS falhar:** a reserva é gravada antes da publicação; se a publicação falhar, a reserva continua válida, mas o cliente não é avisado.
- **Atraso na expiração:** a varredura roda a cada 1 minuto, então uma reserva pode permanecer ativa até cerca de 1 minuto além do prazo (a venda, porém, já é recusada no horário exato).
- **Concorrência limitada:** por causa do limite do Learner Lab (seção 9), no máximo 4 interesses são processados ao mesmo tempo; o excedente de um pico é recusado e o cliente precisa tentar de novo.
- **Site só por HTTP:** o S3 não oferece HTTPS para sites estáticos, e o CloudFront, que resolveria isso, não está entre os serviços do Learner Lab. O navegador mostra um aviso de conexão não segura ao abrir o site. As chamadas à API usam HTTPS.
- **Prazo do e-mail em UTC:** o horário limite da reserva aparece no e-mail em UTC (3 horas a mais que o horário de Brasília).
- **Inscrição manual:** cada cliente precisa estar inscrito e ter confirmado a inscrição no tópico, com o filtro do próprio e-mail, conforme simplificação permitida pelo enunciado.

## 11. Decisões de projeto

| Decisão | Alternativas consideradas | Motivo |
|---|---|---|
| **CloudFormation + `deploy.sh`** | Criar tudo pelo console; SAM/Terraform | Reproduzível com um comando, qualquer integrante consegue implantar; SAM/Terraform exigiriam ferramentas extras e conflitam com as restrições do Learner Lab (papéis IAM, credenciais temporárias) |
| **Reserva com prazo e fila** | Apenas avisar que o livro está disponível | Sem reserva, dois clientes poderiam ir à loja atrás do mesmo exemplar; com reserva, o problema de concorrência é tratado explicitamente |
| **Transações condicionais do DynamoDB** | Locks distribuídos; filas FIFO | Atômicas, sem servidor de lock, sem estado extra para gerenciar |
| **Alocação disparada pelo DynamoDB Stream** | Chamar a alocação dentro de cada Lambda que devolve estoque | Desacopla chegada/expiração do envio de e-mails e centraliza a regra de quem recebe o exemplar |
| **Varredura agendada a cada minuto** | TTL do DynamoDB | O TTL pode atrasar até 48 h para apagar um item, inaceitável para um prazo de minutos |
| **SNS com filter policy** | SES | O SES costuma ser bloqueado no Learner Lab; o enunciado já pressupõe inscrição em tópico |
| **Concorrência reservada nas Lambdas** | Sem limite (padrão da AWS) | O Learner Lab permite no máximo 10 Lambdas simultâneas e pode desativar a conta (seção 9); com o limite, um pico de acessos é recusado em vez de derrubar a conta |
| **Página web estática no S3** | CLI local | Interface acessível de qualquer navegador e totalmente hospedada na AWS |
