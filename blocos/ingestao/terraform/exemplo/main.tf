# Raiz minima para o emulador: cria dois topicos e chama o modulo.
terraform {
  required_version = ">= 1.5"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
  }
}

provider "aws" {
  region = "us-east-1"
}

resource "aws_sns_topic" "origem" {
  for_each = toset(["pedidos-canal-a", "pedidos-canal-b"])
  name     = "ingestao-exemplo-${each.key}"
}

module "ingestao" {
  source     = "../"
  assinatura = "ingestao-exemplo"
  topicos    = { for nome, topico in aws_sns_topic.origem : nome => topico.arn }
}

output "topicos" {
  value = { for nome, topico in aws_sns_topic.origem : nome => topico.arn }
}

output "filas" {
  value = module.ingestao.filas
}

output "filas_de_mortas" {
  value = module.ingestao.filas_de_mortas
}

output "identificador_da_politica" {
  value = module.ingestao.identificador_da_politica
}
