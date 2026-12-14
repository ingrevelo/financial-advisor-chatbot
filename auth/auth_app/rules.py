"""Rules for usernames and passwords, shared by registration and the seed account."""

import re

USERNAME_PATTERN = re.compile(r"^[a-z0-9_.-]{3,32}$")
MIN_PASSWORD_CHARS = 8
MAX_PASSWORD_CHARS = 128  # argon2 cost grows with length, so cap what an anonymous caller can send
