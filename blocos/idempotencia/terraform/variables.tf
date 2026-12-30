variable "nome_da_tabela" {
  description = "Nome da tabela de chaves. A politica de acesso usa o mesmo nome, com o sufixo -acesso."
  type        = string
}

variable "rotulos" {
  description = "Rotulos aplicados a todos os recursos do modulo."
  type        = map(string)
  default     = {}
}
