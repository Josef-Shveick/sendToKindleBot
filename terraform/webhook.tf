data "aws_api_gateway_resource" "webhook" {
  rest_api_id = local.webhook_gateway.api_id
  path        = "/SendToKindleBot"
}

# POST takes precedence over the existing ANY proxy at the same URL.
resource "aws_api_gateway_method" "telegram" {
  rest_api_id   = local.webhook_gateway.api_id
  resource_id   = data.aws_api_gateway_resource.webhook.id
  http_method   = "POST"
  authorization = "NONE"
}

resource "aws_api_gateway_integration" "telegram" {
  rest_api_id             = aws_api_gateway_method.telegram.rest_api_id
  resource_id             = aws_api_gateway_method.telegram.resource_id
  http_method             = aws_api_gateway_method.telegram.http_method
  type                    = "AWS"
  integration_http_method = "POST"
  uri                     = aws_lambda_function.kindlebot.invoke_arn
  passthrough_behavior    = "NEVER"
  request_parameters = {
    "integration.request.header.X-Amz-Invocation-Type" = "'Event'"
  }
  request_templates = {
    "application/json" = "{\"telegram_update\": $input.json('$')}"
  }
}

resource "aws_api_gateway_method_response" "accepted" {
  rest_api_id = aws_api_gateway_method.telegram.rest_api_id
  resource_id = aws_api_gateway_method.telegram.resource_id
  http_method = aws_api_gateway_method.telegram.http_method
  status_code = "200"
}

resource "aws_api_gateway_integration_response" "accepted" {
  rest_api_id = aws_api_gateway_integration.telegram.rest_api_id
  resource_id = aws_api_gateway_integration.telegram.resource_id
  http_method = aws_api_gateway_integration.telegram.http_method
  status_code = aws_api_gateway_method_response.accepted.status_code
  response_templates = {
    "application/json" = "{}"
  }
}

resource "aws_api_gateway_deployment" "webhook" {
  rest_api_id = local.webhook_gateway.api_id
  triggers = {
    configuration = sha1(jsonencode([
      aws_api_gateway_method.telegram.http_method,
      aws_api_gateway_integration.telegram.uri,
      aws_api_gateway_integration.telegram.request_parameters,
      aws_api_gateway_integration.telegram.request_templates,
      aws_api_gateway_integration.telegram.passthrough_behavior,
      aws_api_gateway_integration_response.accepted.status_code,
      aws_api_gateway_integration_response.accepted.response_templates,
    ]))
  }
  lifecycle {
    create_before_destroy = true
  }
}

import {
  to = aws_api_gateway_stage.webhook
  id = "${local.webhook_gateway.api_id}/${local.webhook_gateway.stage}"
}

resource "aws_api_gateway_stage" "webhook" {
  rest_api_id   = local.webhook_gateway.api_id
  stage_name    = local.webhook_gateway.stage
  deployment_id = aws_api_gateway_deployment.webhook.id
  description   = "Created by AWS Lambda"
  depends_on = [
    aws_lambda_permission.telegram_webhook,
    aws_lambda_function_event_invoke_config.telegram,
  ]
}
