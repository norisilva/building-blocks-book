# O que a assinatura precisa em um broker gerenciado. Nenhuma linha do bloco usa estes recursos.
resource "aws_sqs_queue" "mortas" {
  for_each = var.topicos

  name                      = "${var.assinatura}-${each.key}-mortas"
  message_retention_seconds = var.retencao_mortas_segundos
}

resource "aws_sqs_queue" "assinatura" {
  for_each = var.topicos

  name                       = "${var.assinatura}-${each.key}"
  visibility_timeout_seconds = var.visibilidade_segundos

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.mortas[each.key].arn
    maxReceiveCount     = var.max_entregas
  })
}

# So o topico de origem pode escrever na fila.
data "aws_iam_policy_document" "entrega" {
  for_each = var.topicos

  statement {
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.assinatura[each.key].arn]

    principals {
      type        = "Service"
      identifiers = ["sns.amazonaws.com"]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [each.value]
    }
  }
}

resource "aws_sqs_queue_policy" "entrega" {
  for_each = var.topicos

  queue_url = aws_sqs_queue.assinatura[each.key].id
  policy    = data.aws_iam_policy_document.entrega[each.key].json
}

# Entrega crua: a fila recebe o CloudEvents como foi publicado, sem o envelope do topico.
resource "aws_sns_topic_subscription" "assinatura" {
  for_each = var.topicos

  topic_arn            = each.value
  protocol             = "sqs"
  endpoint             = aws_sqs_queue.assinatura[each.key].arn
  raw_message_delivery = true

  depends_on = [aws_sqs_queue_policy.entrega]
}

# Ler, confirmar (apagar) e rejeitar com atraso (mudar a visibilidade).
data "aws_iam_policy_document" "leitura" {
  statement {
    actions = [
      "sqs:ReceiveMessage",
      "sqs:DeleteMessage",
      "sqs:ChangeMessageVisibility",
      "sqs:GetQueueAttributes",
    ]
    resources = [for fila in aws_sqs_queue.assinatura : fila.arn]
  }
}

resource "aws_iam_policy" "leitura" {
  name   = "${var.assinatura}-leitura"
  policy = data.aws_iam_policy_document.leitura.json
}
