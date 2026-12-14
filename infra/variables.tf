variable "env" {
  description = "Environment name, used in resource names."
  type        = string
  default     = "local"
}

variable "image_tag" {
  description = "Tag of the pulse-api image to run."
  type        = string
  default     = "0.1.0"
}

variable "proxy_port" {
  description = "Host port the proxy listens on."
  type        = number
  default     = 8090
}

variable "replicas" {
  description = "How many API containers to run behind the proxy."
  type        = number
  default     = 2
}

variable "api_key" {
  description = "Shared API key the service requires on /predict. Pass with -var or TF_VAR_api_key; never commit a real one."
  type        = string
  default     = "devkey"
  sensitive   = true
}
