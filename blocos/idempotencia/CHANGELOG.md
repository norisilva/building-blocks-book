# Mudanças

## 1.0.1

- Corpo menor que o `Content-Length` responde 400 e não reserva mais a chave.
- Conclusão com campo desconhecido responde 422, como o esquema do contrato já dizia.
- Arquivo travado por outro processo: a espera pedida ao SQLite cai de 5 s para 1 s antes do 503. No Windows, a espera medida foi de cerca de 1,8 s.
- `como_falha.modos`, no descritor, cita a queda entre o efeito e a conclusão, a perda do arquivo de chaves e o arquivo travado.
- `IDEMPOTENCIA_PORTA` com dígitos demais encerra com uma mensagem que cita a variável.
- O contrato lista o 400 e o 413 de consulta e liberação que trazem corpo.

## 1.0.0

- Reserva, conclusão, liberação e consulta de chave, com `dono` da reserva e prazos configuráveis por chamada.
- Contrato em `contrato/openapi.json`.
- Módulo Terraform da tabela que substituiria o arquivo local.
