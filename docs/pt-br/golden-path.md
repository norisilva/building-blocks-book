# Guia de Golden Path

Idioma - [English](../en/golden-path.md) | [Português (BR)](golden-path.md)

A plataforma oferece dois Golden Paths explícitos e executáveis unificados sob o comando `python -m bb`. Execute todo comando `python -m bb` a partir da raiz do repositório, porque `bb` é um pacote deste repositório e não é instalado.

## Golden Path do Consumidor - Adoção de Building Blocks

1. **Descobrir** - Consulte capacidades prontas antes de escrever código com `python -m bb discover --query "<need>"`, em português com `python -m bb discover --query "<necessidade>" --locale pt-BR`, ou pelo servidor MCP `python -m catalog mcp`.
2. **Inicializar** - Gere um produto executável e as configurações iniciais dos três blocos de mensageria com `python -m bb init-product <name> --dir <path>`. O comando se recusa a sobrescrever um produto existente sem `--force`.
3. **Validar** - Verifique todos os arquivos contra os contratos dos blocos com `python -m bb validate <config_dir>`.
4. **Executar Localmente** - Suba todo o ecossistema local em torno do seu produto com `python -m bb up --dir <path> --free-ports`. Sem `--dir`, o comando executa o produto do desafio, e `--decision <file>` escolhe o módulo de decisão dele. [Enviar um Evento de Exemplo](#enviar-um-evento-de-exemplo) mostra como publicar uma mensagem, acompanhar o fluxo e parar o ambiente.
5. **Provisionar em Nuvem** - Componha os módulos Terraform dos blocos usando `profile = "dev"`, `profile = "standard"` ou `profile = "production"` como em [infra/examples/full-stack/main.tf](../../infra/examples/full-stack/main.tf) e valide com `python -m bb tf-check`.

## Enviar um Evento de Exemplo

O `python -m bb up` imprime uma linha por processo com o endereço dele, depois uma linha `workdir` e o aviso de que tudo está pronto. Com `--free-ports` as portas mudam a cada início, então copie o endereço mostrado na linha `local-transport` e use-o como `<transport-url>`.

- **Publicar** - Salve o script abaixo como `publish_sample.py` e, em um segundo terminal, execute `python publish_sample.py <transport-url>`. Ele envia uma mensagem CloudEvents por `POST /v1/topics/{topic}/messages`, a rota de publicação do [contrato de transporte](transport-contract.md). O tópico `demo.requests` e o tipo `example.demo.requested.v1` são os gerados para um produto inicializado como `demo`. Para outro nome, leia `inputs[0].topic` e `inputs[0].event_type` em `config/ingestion.json`. A resposta é o status 202 com o número de assinaturas que receberam a mensagem.
- **Observar** - Abra `<transport-url>/v1/topics` em um navegador, ou chame `GET /v1/topics` com qualquer cliente HTTP. Cada tópico informa quantas mensagens recebeu. Depois do exemplo, `demo.requests` e `demo.decided` contam uma mensagem cada, assim como os tópicos em que `distributor` e `communication` publicam. A assinatura `audit`, que o runtime cria nesses últimos tópicos, mantém os eventos finais em `pending`, porque nenhum processo local os consome. Uma contagem `dead` acima de zero em qualquer outra assinatura aponta para o bloco que não conseguiu tratar a mensagem.
- **Parar** - Pressione Ctrl+C no terminal que executa o `python -m bb up`. Todos os processos são encerrados e a pasta temporária mostrada na linha `workdir` é removida, então mensagens e registros de idempotência não sobrevivem ao próximo início.

```python
import json
import sys
import urllib.request

event = {
    "specversion": "1.0",
    "id": "sample-1",
    "source": "/manual",
    "type": "example.demo.requested.v1",
    "data": {"id": "sample-1", "email": "reader@example.com"},
}
request = urllib.request.Request(
    sys.argv[1] + "/v1/topics/demo.requests/messages",
    data=json.dumps(event).encode("utf-8"),
    headers={"Content-Type": "application/json"},
)
with urllib.request.urlopen(request) as response:
    print(response.status, response.read().decode("utf-8"))
```

## Golden Path do Produtor - Criação de Novos Building Blocks

1. **Gerar Esqueleto** - Execute `python -m bb scaffold <block_name> --shape event-driven-capability`.
2. **Definir Contratos** - Escreva os contratos OpenAPI, AsyncAPI e JSON Schema em `contracts/`.
3. **Implementar nas Camadas Hexagonais** - Mantenha `domain/` puro, declare `ports/`, escreva testes de `application/` primeiro e conecte `adapters/` em `bootstrap.py`.
4. **Validar as 16 Fitness Functions** - Execute `python -m bb verify` e `python -m bb test`.
5. **Documentar nos Dois Idiomas** - Preencha `README` e `SPEC` em inglês e português além de `i18n.pt-BR` no `block.json`.

## O que Cada Comando Prova

- `python -m bb verify` é análise estática. Lê arquivos, descritores, contratos, imports e documentos de cada bloco e não executa nenhum bloco.
- `python -m bb test` prova comportamento. Roda a suíte de cada bloco, ferramenta e pacote que descobre e falha quando uma suíte está ausente ou roda zero testes.
- `python challenge/acceptance` prova a composição. Inicia os processos reais e confere os eventos que chegam a cada destino.
- `python -m bb tf-check` formata, valida e testa os módulos Terraform sem aplicá-los em uma conta de nuvem.

Cada prova tem um limite que vale conhecer.

- O verificador protege contra acoplamento acidental, não contra ofuscação deliberada: um código escrito para esconder um import da análise estática pode passar por ele. A CLI do verificador para com um erro depois de um limite de tempo, em vez de travar, e a flag `--timeout` define esse limite, como descreve o [guia do verificador](../../tools/verifier/README.pt-BR.md).
- A checagem de segurança de expressões regulares aplicada à configuração é um orçamento estático conservador, não uma garantia, e a configuração é tratada como entrada confiável escrita pelo operador.
- A prova de aceite sonda as regras de decisão nos valores de limite de cada canal, em valores distantes dos limites e em valores sorteados a partir de uma semente naquela execução, então mostra concordância nesses pontos e não em todo valor possível.

## Contrato do Produto

O `python -m bb up --dir <path>` e a prova de aceite tratam o produto como uma caixa-preta que cumpre quatro pontos.

- **Pacote** - A pasta do produto contém um pacote chamado `product`, iniciado com `python -m product`, e uma pasta `config/` com um arquivo de configuração por bloco de mensageria.
- **Endereço** - O processo escuta em `PRODUCT_HOST`, por padrão `127.0.0.1`, e em `PRODUCT_PORT`, por padrão `8200`. A porta `0` pede uma porta livre ao sistema operacional.
- **Linha de escuta** - Depois de abrir a porta, o processo escreve na saída padrão uma linha JSON com `"message": "listening"` e o inteiro `port`. O runtime lê a porta real nessa linha, então um produto que nunca a escreve é dado como não iniciado.
- **Saúde** - `GET /health` responde 200 enquanto o produto pode receber requisições. O runtime consulta essa rota antes de iniciar os blocos que chamam o produto.

## Variáveis de Ambiente

Cada variável sobrescreve o valor correspondente da configuração. O descritor `block.json` de cada bloco lista as suas em `configuration.environment_variables`.

| Variáveis | Lidas por | Significado |
| --- | --- | --- |
| `CATALOG_CONFIG`, `CATALOG_ROOTS`, `CATALOG_HOST`, `CATALOG_PORT` | `catalog` | Caminho do arquivo de configuração, endereço de escuta e escolha de backend daquele processo |
| `IDEMPOTENCY_CONFIG`, `IDEMPOTENCY_HOST`, `IDEMPOTENCY_PORT`, `IDEMPOTENCY_DATA`, `IDEMPOTENCY_STORAGE_BACKEND`, `IDEMPOTENCY_DYNAMODB_TABLE` | `idempotency` | Caminho do arquivo de configuração, endereço de escuta e escolha de backend daquele processo |
| `INGESTION_CONFIG`, `INGESTION_HOST`, `INGESTION_PORT`, `INGESTION_TRANSPORT_BACKEND` | `ingestion` | Caminho do arquivo de configuração, endereço de escuta e escolha de backend daquele processo |
| `DISTRIBUTOR_CONFIG`, `DISTRIBUTOR_HOST`, `DISTRIBUTOR_PORT`, `DISTRIBUTOR_TRANSPORT_BACKEND` | `distributor` | Caminho do arquivo de configuração, endereço de escuta e escolha de backend daquele processo |
| `COMMUNICATION_CONFIG`, `COMMUNICATION_HOST`, `COMMUNICATION_PORT`, `COMMUNICATION_TRANSPORT_BACKEND` | `communication` | Caminho do arquivo de configuração, endereço de escuta e escolha de backend daquele processo |
| `TRANSPORT_HOST`, `TRANSPORT_PORT`, `TRANSPORT_DATA` | `tools/local-transport` | Caminho do arquivo de configuração, endereço de escuta e escolha de backend daquele processo |
| `TRANSPORT_URL` | `ingestion`, `distributor`, `communication` | URL base do transporte HTTP quando o backend é o local |
| `AWS_REGION`, `AWS_ENDPOINT_URL` | `ingestion`, `distributor`, `communication` | Região e endpoint alternativo do adaptador de nuvem opcional |
| `PRODUCT_HOST`, `PRODUCT_PORT` | o produto | Endereço de escuta do processo do produto |
| `TF_CMD` | `python -m bb tf-check` | Caminho do binário do Terraform quando `terraform` não está no `PATH` |
| `BB_DEBUG` | `python -m bb` | Quando definida, a `bb` mostra o traceback de um erro interno inesperado; sem ela, o erro sai em uma linha com código de saída 70 |
