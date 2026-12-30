# Exceção: dependência de provedor e de biblioteca externa

A ADR-01 trata a dependência de um provedor específico como exceção, decidida e registrada. Esta pasta é uma delas, e a única do repositório com dependência externa em Python.

## O que depende

- `boto3==1.45.10`, em `requirements.txt`.
- As interfaces de tópico (SNS) e de fila (SQS) do provedor, usadas só contra o emulador desta máquina.

## Motivo

Mostrar que o contrato do transporte pode ser cumprido por um broker gerenciado sem mudar nenhum bloco. Com a biblioteca padrão, seria preciso escrever à mão a assinatura dos pedidos, a paginação e a leitura dos erros, e isso desviaria do que a ponte mostra.

## Custo de saída

- **Para os blocos, nenhum código.** Eles falam o contrato HTTP. Trocar a ponte pelo `transporte-local` é mudar `TRANSPORTE_URL`.
- **Para a ponte, dois módulos.** `emulador.py` cria os clientes e `filas.py` traduz o modelo. As rotas e a validação não conhecem o provedor, fora a classe `Indisponivel`.
- **Mensagens pendentes e mortas não migram.** É preciso esvaziar as assinaturas antes da troca, ou ler de uma ponta e publicar na outra.
- **Os recursos ficam no provedor** até alguém apagá-los pelo prefixo.
