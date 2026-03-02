locals {
  cloudsql_instance_name = "hospo-${var.environment}-pg"
  cloudsql_db_name       = "hospo_dash"
  cloudsql_user_name     = "hospo_app"

  cloudsql_password_secret_id = "cloudsql-${var.environment}-app-password"
}

resource "google_secret_manager_secret" "cloudsql_app_password" {
  secret_id = local.cloudsql_password_secret_id

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_version" "cloudsql_app_password" {
  secret      = google_secret_manager_secret.cloudsql_app_password.id
  secret_data = random_password.cloudsql_app_password.result
}

resource "random_password" "cloudsql_app_password" {
  length  = 32
  special = true
}

resource "google_sql_database_instance" "postgres" {
  name             = local.cloudsql_instance_name
  database_version = "POSTGRES_15"
  region           = var.region

  settings {
    tier = var.cloudsql_tier

    ip_configuration {
      ipv4_enabled    = false
      private_network = var.vpc_network_self_link
    }
  }

  lifecycle {
    precondition {
      condition     = var.vpc_network_self_link != null
      error_message = "var.vpc_network_self_link must be set to use private IP for Cloud SQL."
    }
  }
}

resource "google_sql_database" "app" {
  name     = local.cloudsql_db_name
  instance = google_sql_database_instance.postgres.name
}

resource "google_sql_user" "app" {
  name     = local.cloudsql_user_name
  instance = google_sql_database_instance.postgres.name
  password = random_password.cloudsql_app_password.result
}
