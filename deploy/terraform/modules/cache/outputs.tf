output "primary_endpoint_address" {
  value = aws_elasticache_replication_group.this.primary_endpoint_address
}

output "port" {
  value = aws_elasticache_replication_group.this.port
}

output "replication_group_id" {
  description = "For CloudWatch alarms (DatabaseMemoryUsagePercentage, Evictions must stay 0)."
  value       = aws_elasticache_replication_group.this.id
}

output "security_group_id" {
  value = aws_security_group.redis.id
}
