output "url" {
  description = "QDRANT_URL for the app. Self-hosted is plain HTTP inside the VPC until TLS is set up (TODO)."
  value       = local.self_hosted ? "http://${aws_instance.qdrant[0].private_ip}:6333" : var.managed_url

  precondition {
    condition     = local.self_hosted || var.managed_url != null
    error_message = "Set managed_url when mode = managed."
  }
}

output "security_group_id" {
  value = local.self_hosted ? aws_security_group.qdrant[0].id : null
}
