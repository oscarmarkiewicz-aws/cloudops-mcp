output "role_name" {
  value = aws_iam_role.readonly.name
}

output "role_arn" {
  description = "Use as role_arn of the cloudops-mcp profile in ~/.aws/config"
  value       = aws_iam_role.readonly.arn
}

output "max_session_duration" {
  value = aws_iam_role.readonly.max_session_duration
}
