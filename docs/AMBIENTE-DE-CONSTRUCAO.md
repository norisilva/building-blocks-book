# Ambiente de construção

Este documento descreve a máquina em que o repositório foi construído, para quem implementa os blocos. Não é requisito para o leitor: o leitor precisa só de Python 3.11 ou mais novo. O que está aqui foi conferido em 29 de dezembro de 2026, e cada item diz como foi conferido. O emulador foi conferido de novo em 30 de dezembro, com `podman ps` e `http://localhost:4566/_localstack/info`.

Os caminhos usam as variáveis do Windows `LOCALAPPDATA` e `APPDATA`, para não gravar nome de usuário no repositório.

## 1. O que existe

| Ferramenta | Versão | Onde está | Está no PATH? |
| :---- | :---- | :---- | :---- |
| Python, comando `python` | 3.15.3 | no PATH | sim |
| Python 3.11, comando `py -3.11` | 3.11.9 | lançador `py` | sim |
| Terraform | 1.17.3 | `%LOCALAPPDATA%\Microsoft\WinGet\Packages\Hashicorp.Terraform_Microsoft.Winget.Source_8wekyb3d8bbwe\terraform.exe` | **não** |
| `tflocal` e `awslocal` | pacote instalado no Python 3.15 | `%APPDATA%\Python\Python315\Scripts\tflocal` e `awslocal` (scripts Python, com `.bat` ao lado) | **não** |
| AWS CLI | versão 2 | `%LOCALAPPDATA%\Programs\Amazon\AWSCLIV2\aws.exe` | **não** |
| Podman | instalado | no PATH | sim |
| LocalStack, edição `pro`, com licença ativa | 2026.12.2 | contêiner `localstack-aws` no Podman, imagem `localstack/localstack-pro:latest`, em `http://localhost:4566` | não se aplica |

Há um perfil `localstack` na configuração da AWS CLI, com região `us-east-1` e `endpoint_url` em `http://localhost:4566`. As credenciais desse perfil são fictícias e ficam fora do repositório.

Consequência para quem implementa: `terraform`, `tflocal` e `aws` respondem "command not found" em bash e em PowerShell. Isso **não** quer dizer que não estão instalados. Use o caminho completo. Nenhum README pode afirmar que a máquina não tem Terraform.

Não há Docker. Não há conta de nuvem neste trabalho: nada é aplicado em provedor real.

## 2. Como chamar

`tflocal` procura o Terraform no PATH ou na variável `TF_CMD`. Em bash:

```
export TF_CMD="$LOCALAPPDATA/Microsoft/WinGet/Packages/Hashicorp.Terraform_Microsoft.Winget.Source_8wekyb3d8bbwe/terraform.exe"
TFLOCAL="$APPDATA/Python/Python315/Scripts/tflocal"
AWS="$LOCALAPPDATA/Programs/Amazon/AWSCLIV2/aws.exe"

python "$TFLOCAL" init -input=false
python "$TFLOCAL" validate
python "$TFLOCAL" apply -auto-approve -input=false
"$AWS" --profile localstack sqs list-queues
python "$TFLOCAL" destroy -auto-approve -input=false
```

Em PowerShell:

```
$env:TF_CMD = "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Hashicorp.Terraform_Microsoft.Winget.Source_8wekyb3d8bbwe\terraform.exe"
$tflocal = "$env:APPDATA\Python\Python315\Scripts\tflocal"
$aws = "$env:LOCALAPPDATA\Programs\Amazon\AWSCLIV2\aws.exe"

python $tflocal init -input=false
python $tflocal validate
python $tflocal apply -auto-approve -input=false
& $aws --profile localstack sqs list-queues
python $tflocal destroy -auto-approve -input=false
```

Para saber se o LocalStack está de pé: `podman ps` mostra o contêiner `localstack-aws`, `http://localhost:4566/_localstack/health` responde com a lista de serviços e `http://localhost:4566/_localstack/info` responde com a versão e a edição. Se ele estiver parado, `podman start localstack-aws`. Há outro contêiner, `localstack`, da edição comunitária 4.12.0, que está parado e não é o que se usa.

## 3. O que foi conferido, e como

Rodado em 29 de dezembro de 2026, numa pasta temporária fora do repositório, com um módulo de prova de cinco recursos. Esta prova foi registrada quando o emulador era a edição comunitária 4.12.0 e não foi repetida no atual. O que rodou para cada módulo está no README do bloco.

- `tflocal init`, `validate` e `apply` terminaram com sucesso, com o provedor `hashicorp/aws` baixado do registro público. Foram criados um tópico de notificação, duas filas, a ligação entre o tópico e uma fila, a política de desvio para a fila de mensagens mortas e uma tabela de chave e valor com expiração por registro.
- A AWS CLI, com o perfil `localstack`, listou as duas filas e mostrou a expiração da tabela como `ENABLED` no campo `expira_em`.
- Uma mensagem publicada no tópico pela AWS CLI foi lida na fila.
- `tflocal destroy` removeu os cinco recursos.

O que se aprendeu e vale para os módulos:

- Cada fila levou cerca de 25 segundos para ser criada no LocalStack. Um `apply` com várias filas leva minutos. Não é falha.
- A mensagem chegou à fila **sem** política de permissão na fila. O emulador não cobrou permissão. Logo, o `apply` no LocalStack prova que os recursos são criados e ligados; **não** prova que a política de permissão está certa. O README de cada módulo diz isso.
- `tflocal` não deixou arquivo de sobreposição de provedor na pasta depois de rodar. Ficaram `.terraform/`, `.terraform.lock.hcl` e os arquivos de estado. O `.gitignore` da raiz cobre `.terraform/`, o estado e o arquivo `localstack_providers_override.tf`, caso apareça. O `.terraform.lock.hcl` é versionado.

O que **não** foi conferido: aplicação em conta real de nuvem, custo, permissão e comportamento da expiração nativa sob carga.

## 4. Python: duas versões, e por que isso importa

O comando `python` roda a 3.15.3. A versão mínima declarada do repositório é a 3.11. As duas diferem em pontos que escondem defeito:

- No Windows, a codificação padrão de `open()` é UTF-8 na 3.15 e é a página de código local na 3.11. Conferido nesta máquina: `locale.getpreferredencoding(False)` devolve `utf-8` na 3.15 e `cp1252` na 3.11. Um `open()` sem `encoding` passa nos testes com `python` e corrompe texto acentuado com `py -3.11`.
- Sintaxe e módulos que só existem a partir da 3.12 rodam com `python` e quebram na 3.11.

Por isso, a versão mínima só pode ser afirmada depois de rodar os testes com as duas (`docs/ARQUITETURA.md`, seções 6 e 7.8):

```
python -m unittest discover -s testes -t .
py -3.11 -m unittest discover -s testes -t .
```
