output "state_machine_arn" {
  description = "ARN of the llm-arena-match state machine (used by the API stack)."
  value       = aws_sfn_state_machine.match.arn
}

output "task_definition_arn" {
  value = aws_ecs_task_definition.contestant.arn
}

output "lambda_arns" {
  value = { for k, f in aws_lambda_function.match : k => f.arn }
}
