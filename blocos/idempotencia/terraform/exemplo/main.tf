provider "aws" {
  region = "us-east-1"
}

module "idempotencia" {
  source = "../"

  nome_da_tabela = "exemplo-idempotencia"
  rotulos        = { bloco = "idempotencia" }
}

output "nome_da_tabela" {
  value = module.idempotencia.nome_da_tabela
}

output "identificador_da_tabela" {
  value = module.idempotencia.identificador_da_tabela
}

output "identificador_da_politica" {
  value = module.idempotencia.identificador_da_politica
}
