output "url" {
  description = "Base URL the stack answers on."
  value       = "http://localhost:${var.proxy_port}"
}

output "api_container_names" {
  description = "Names of the API replica containers."
  value       = docker_container.api[*].name
}

output "image" {
  description = "API image name and tag."
  value       = docker_image.api.name
}
