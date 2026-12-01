output "kms_key_arn" {
  value = aws_kms_key.cell.arn
}

output "kms_key_id" {
  value = aws_kms_key.cell.key_id
}

output "kms_alias_name" {
  description = "What the app uses as the KEK id for envelope encryption (ADR 0067)."
  value       = aws_kms_alias.cell.name
}

output "secret_arns" {
  description = "Secret ARN per key passed in `secrets`."
  value       = { for key, secret in aws_secretsmanager_secret.this : key => secret.arn }
}
