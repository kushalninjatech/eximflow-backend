output "address" {
  description = "Writer endpoint hostname (Multi-AZ failover keeps the same name)."
  value       = aws_db_instance.this.address
}

output "port" {
  value = aws_db_instance.this.port
}

output "instance_arn" {
  value = aws_db_instance.this.arn
}

output "security_group_id" {
  value = aws_security_group.db.id
}

output "master_user_secret_arn" {
  description = "RDS-managed master credentials. Used only by the role bootstrap, never by the app."
  value       = aws_db_instance.this.master_user_secret[0].secret_arn
}
