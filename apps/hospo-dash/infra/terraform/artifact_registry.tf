locals {
  artifact_registry_repo_id_backend = "hospo-backend"
  artifact_registry_repo_id_web     = "hospo-web"
}

resource "google_artifact_registry_repository" "backend" {
  project       = var.project_id
  location      = var.region
  repository_id = local.artifact_registry_repo_id_backend
  description   = "HospoDash backend container images"
  format        = "DOCKER"
}

resource "google_artifact_registry_repository" "web" {
  project       = var.project_id
  location      = var.region
  repository_id = local.artifact_registry_repo_id_web
  description   = "HospoDash web container images"
  format        = "DOCKER"
}

