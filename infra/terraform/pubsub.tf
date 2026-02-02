resource "google_pubsub_topic" "topics" {
  for_each = toset(local.pubsub_topics)
  name     = each.value
}
