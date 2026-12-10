locals {
  secrets   = jsondecode(file("${path.module}/../secrets.json")).Variables
  image_uri = "${aws_ecr_repository.kindlebot.repository_url}@${var.image_digest}"
  webhook_gateway = regex(
    "^https://(?P<api_id>[a-z0-9]+)\\.execute-api\\.(?P<region>[a-z0-9-]+)\\.amazonaws\\.com/(?P<stage>[a-zA-Z0-9_-]+)/SendToKindleBot/?$",
    local.secrets.WEBHOOK_URL
  )
}

resource "aws_lambda_permission" "telegram_webhook" {
  statement_id   = "AllowTelegramWebhookFromApiGateway"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.kindlebot.function_name
  principal      = "apigateway.amazonaws.com"
  source_account = data.aws_caller_identity.current.account_id
  source_arn     = "arn:aws:execute-api:${local.webhook_gateway.region}:${data.aws_caller_identity.current.account_id}:${local.webhook_gateway.api_id}/${local.webhook_gateway.stage}/POST/SendToKindleBot"
}

# The deployed REST resource uses ANY. Keep the grant scoped to its exact
# account, API, stage and path while allowing the gateway's method to match.
resource "aws_lambda_permission" "telegram_webhook_gateway_method" {
  statement_id   = "AllowTelegramWebhookGatewayMethod"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.kindlebot.function_name
  principal      = "apigateway.amazonaws.com"
  source_account = data.aws_caller_identity.current.account_id
  source_arn     = "arn:aws:execute-api:${local.webhook_gateway.region}:${data.aws_caller_identity.current.account_id}:${local.webhook_gateway.api_id}/${local.webhook_gateway.stage}/*/SendToKindleBot"
}

# Adopt the live recovery grant on the next deployment.
import {
  to = aws_lambda_permission.telegram_webhook_gateway_method
  id = "SendToKindleBot/AllowTelegramWebhookGatewayMethod"
}

resource "aws_lambda_function" "kindlebot" {
  function_name = "SendToKindleBot"
  role          = aws_iam_role.lambda_exec.arn
  package_type  = "Image"
  image_uri     = local.image_uri
  memory_size   = 512
  timeout       = 60
  architectures = ["x86_64"]

  environment {
    variables = sensitive(local.secrets)
  }

  lifecycle {
    ignore_changes = [
      reserved_concurrent_executions,
    ]
  }
}

moved {
  from = aws_lambda_function_event_invoke_config.failure_notification
  to   = aws_lambda_function_event_invoke_config.telegram
}

resource "aws_lambda_function_event_invoke_config" "telegram" {
  function_name                = aws_lambda_function.kindlebot.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}
