"""Names shared across the integration."""

DOMAIN = "scene_automation"

CONF_ROOMS_FILE = "rooms_file"
CONF_POLICY_FILE = "policy_file"
DEFAULT_ROOMS_FILE = "lighting/rooms.toml"
DEFAULT_POLICY_FILE = "lighting/policy.json"

EVENT_DECISION = "scene_automation_decision"

# Lights take a moment to follow whoever set them, so a room's lighting is read once that has passed.
SETTLE_SECONDS = 15
