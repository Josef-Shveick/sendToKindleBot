locals {
  secrets   = jsondecode(file("${path.module}/../secrets.json")).Variables
  image_uri = "${aws_ecr_repository.kindlebot.repository_url}@${var.image_digest}"
}

resource "aws_lambda_function" "kindlebot" {
  function_name = "SendToKindleBot"
  role          = aws_iam_role.lambda_exec.arn
  package_type  = "Image"
  image_uri     = local.image_uri
  memory_size   = 512
  timeout       = 30
  architectures = ["x86_64"]

  environment {
    variables = merge(local.secrets, {
      WORKER_FUNCTION_NAME = aws_lambda_function.worker.function_name
    })
  }

  depends_on = [aws_iam_role_policy.dispatch]

  lifecycle {
    ignore_changes = [
      reserved_concurrent_executions,
    ]
  }
}
