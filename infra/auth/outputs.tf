output "session_secret_arn" {
  value = aws_secretsmanager_secret.session_hmac.arn
}

output "authorizer_function_name" {
  value = aws_lambda_function.authorizer.function_name
}

output "authorizer_function_arn" {
  value = aws_lambda_function.authorizer.arn
}

output "authorizer_invoke_arn" {
  value = aws_lambda_function.authorizer.invoke_arn
}

output "redeem_function_name" {
  value = aws_lambda_function.redeem.function_name
}

output "redeem_function_arn" {
  value = aws_lambda_function.redeem.arn
}

output "redeem_invoke_arn" {
  value = aws_lambda_function.redeem.invoke_arn
}
