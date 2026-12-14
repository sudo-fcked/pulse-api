variable "environment" {
  type        = string
  description = "Environment name, used to name the network and containers."
  default     = "local"
}

variable "image_tag" {
  type        = string
  description = "Tag of the pulse-api image to run. Also reported as MODEL_VERSION."
  default     = "0.1.0"
}

variable "replicas" {
  type        = number
  description = "Number of API replicas behind the proxy."
  default     = 2
}

variable "proxy_port" {
  type        = number
  description = "Host port the nginx proxy publishes."
  default     = 8090
}

variable "api_key" {
  type        = string
  description = "API key required on /predict. Laptop default only; override outside local use."
  default     = "laptop-dev-key"
  sensitive   = true
}
