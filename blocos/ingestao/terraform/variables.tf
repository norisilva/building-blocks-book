variable "topicos" {
  description = "Topicos de origem ja existentes: nome curto => identificador (ARN) do topico."
  type        = map(string)

  validation {
    condition     = length(var.topicos) > 0 && alltrue([for nome in keys(var.topicos) : can(regex("^[A-Za-z0-9_-]+$", nome))])
    error_message = "Informe ao menos um topico, com nome curto de letras, digitos, hifen e sublinhado."
  }
}

variable "assinatura" {
  description = "Nome da assinatura, igual ao da configuracao do bloco."
  type        = string
}

variable "max_entregas" {
  description = "Entregas antes do desvio para a fila de mensagens mortas."
  type        = number
  default     = 5
}

variable "visibilidade_segundos" {
  description = "Prazo em que a mensagem lida fica invisivel, em segundos inteiros."
  type        = number
  default     = 30

  validation {
    condition     = floor(var.visibilidade_segundos) == var.visibilidade_segundos
    error_message = "visibilidade_segundos precisa ser inteiro."
  }
}

variable "retencao_mortas_segundos" {
  description = "Retencao das mensagens mortas, em segundos."
  type        = number
  default     = 1209600
}
