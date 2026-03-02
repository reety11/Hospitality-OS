locals {
  vpc_connector_name = "hospo-${var.environment}-connector"
}

resource "google_vpc_access_connector" "serverless" {
  name          = local.vpc_connector_name
  region        = var.region
  network       = var.vpc_network_self_link
  ip_cidr_range = var.vpc_connector_cidr

  lifecycle {
    precondition {
      condition     = var.vpc_network_self_link != null
      error_message = "var.vpc_network_self_link must be set to create a Serverless VPC Access connector."
    }
  }
}

