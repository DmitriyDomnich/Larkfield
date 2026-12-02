output "table_name" {
  value = aws_dynamodb_table.chat.name
}

output "api_policy_arn" {
  value = aws_iam_policy.api.arn
}
