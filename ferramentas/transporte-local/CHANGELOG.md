# Histórico

## 1.0.0

- Primeira versão: publicação, assinatura, leitura com espera, confirmação, rejeição, mensagens mortas com reenvio, `/v1/topicos` e `/saude`.
- Leitura interrompida por queda de conexão que o servidor percebe não gasta entrega.
- Corpo com mais de 100 níveis de aninhamento é recusado na publicação, para não travar a leitura.
- Erro inesperado responde 500 e desfaz a leitura.
- `/saude` percebe a trava que só impede a escrita, e a espera pelo arquivo tem prazo único de 2 segundos.
- Corpo incompleto ou lento demais responde 400.
- Atributos opcionais do evento têm o tipo conferido pelo OpenAPI.
