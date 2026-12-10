resource "aws_lambda_function" "worker" {
  function_name = "SendToKindleBot-worker"
  role          = aws_iam_role.worker.arn
  package_type  = "Image"
  image_uri     = local.image_uri
  memory_size   = 512
  timeout       = 60
  architectures = ["x86_64"]

  image_config {
    command = ["bot.process_update"]
  }

  environment {
    variables = local.secrets
  }

  depends_on = [aws_iam_role_policy_attachment.worker_logs]
}

resource "aws_lambda_function_event_invoke_config" "worker" {
  function_name                = aws_lambda_function.worker.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60

  destination_config {
    on_failure {
      destination = aws_lambda_function.kindlebot.arn
    }
  }

  depends_on = [aws_iam_role_policy.notify_failure]
}

# The webhook function also receives asynchronous worker failure records.
resource "aws_lambda_function_event_invoke_config" "failure_notification" {
  function_name          = aws_lambda_function.kindlebot.function_name
  maximum_retry_attempts = 0
}

resource "aws_iam_role" "worker" {
  name               = "SendToKindleBot-worker"
  assume_role_policy = aws_iam_role.lambda_exec.assume_role_policy
}

resource "aws_iam_role_policy_attachment" "worker_logs" {
  role       = aws_iam_role.worker.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "dispatch" {
  name = "invoke-delivery-worker"
  role = aws_iam_role.lambda_exec.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = aws_lambda_function.worker.arn
    }]
  })
}

resource "aws_iam_role_policy" "notify_failure" {
  name = "notify-delivery-failure"
  role = aws_iam_role.worker.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = aws_lambda_function.kindlebot.arn
    }]
  })
}
