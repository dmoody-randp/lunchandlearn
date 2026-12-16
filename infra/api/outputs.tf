output "api_id" {
  value = aws_apigatewayv2_api.api.id
}

output "api_endpoint" {
  description = "Base URL of the HTTP API."
  value       = aws_apigatewayv2_api.api.api_endpoint
}

output "api_lambda_name" {
  value = aws_lambda_function.api.function_name
}

output "authorizer_id" {
  value = aws_apigatewayv2_authorizer.session.id
}
