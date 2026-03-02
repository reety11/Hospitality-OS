locals {
  secret_ids = {
    dev_jwt_secret          = "dev-jwt-secret-${var.environment}"
    xero_client_id          = "xero-client-id-${var.environment}"
    xero_client_secret      = "xero-client-secret-${var.environment}"
    xero_redirect_uri       = "xero-redirect-uri-${var.environment}"
    companies_house_api_key = "companies-house-api-key-${var.environment}"
  }
}

resource "google_secret_manager_secret" "dev_jwt_secret" {
  secret_id = local.secret_ids.dev_jwt_secret

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret" "xero_client_id" {
  secret_id = local.secret_ids.xero_client_id

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret" "xero_client_secret" {
  secret_id = local.secret_ids.xero_client_secret

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret" "xero_redirect_uri" {
  secret_id = local.secret_ids.xero_redirect_uri

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret" "companies_house_api_key" {
  secret_id = local.secret_ids.companies_house_api_key

  replication {
    auto {}
  }
}
