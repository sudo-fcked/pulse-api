terraform {
  required_version = ">= 1.6.0"

  required_providers {
    docker = {
      source  = "kreuzwerker/docker"
      version = "~> 3.0"
    }
  }
}

provider "docker" {}

resource "docker_image" "api" {
  name         = "pulse-api:${var.image_tag}"
  keep_locally = true
}

resource "docker_image" "proxy" {
  name         = "nginx:1.27-alpine"
  keep_locally = true
}

resource "docker_network" "pulse" {
  name = "pulse-${var.env}"
}

resource "docker_container" "api" {
  count = var.replicas

  name  = "pulse-${var.env}-api-${count.index + 1}"
  image = docker_image.api.image_id

  env = [
    "PULSE_API_KEY=${var.api_key}",
    "MODEL_VERSION=${var.image_tag}",
    "ENABLE_CRASH_ENDPOINT=0",
  ]

  restart     = "always"
  memory      = 512
  memory_swap = 1024

  networks_advanced {
    name    = docker_network.pulse.name
    aliases = ["api"]
  }

  healthcheck {
    test         = ["CMD", "python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/health', timeout=2).status == 200 else 1)"]
    interval     = "5s"
    timeout      = "3s"
    retries      = 3
    start_period = "10s"
  }
}

resource "docker_container" "proxy" {
  name  = "pulse-${var.env}-proxy"
  image = docker_image.proxy.image_id

  restart = "always"

  ports {
    internal = 80
    external = var.proxy_port
  }

  networks_advanced {
    name = docker_network.pulse.name
  }

  upload {
    file    = "/etc/nginx/nginx.conf"
    content = file("${path.module}/../proxy/nginx.conf")
  }

  depends_on = [docker_container.api]
}
