# Freeside Shared Just Utilities and User-Defined Functions
set unstable := true

# Formatting helper functions for artifact status logging
msg_found(path, target) := "echo \"=== [Artifact Check] Found '" + path + "' (skipping " + target + ") ===\""
msg_missing(path, target) := "echo \"=== [Artifact Check] Missing '" + path + "' (triggering " + target + ") ===\""

# User-defined function: Checks if <path> exists. Prints skip message if found; prints build message and invokes <target> if missing.
ensure_artifact(path, target) := if path_exists(path) == "true" { msg_found(path, target) } else { msg_missing(path, target) + " && " + quote(just_executable()) + " " + target }

# User-defined function: Checks if directory exists.
dir_exists(path) := path_exists(path)

# User-defined function: Returns shell command execution string if directory exists, otherwise prints skip message.
run_if_dir(dir, command) := if path_exists(dir) == "true" { command } else { "echo \"=== Optional component '" + dir + "' not present (skipping) ===\"" }

