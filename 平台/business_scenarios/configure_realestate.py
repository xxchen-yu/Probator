"""Generate matching local credentials for Probator and its Docker estate target.

Does not inspect container credentials or disable authentication. Run Docker
Compose separately with the generated env file; values are never printed.
"""
from pathlib import Path
import secrets
import sys
import argparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-development", action="store_true",
                        help="enable local API testing on loopback without production browser-CSRF checks")
    args = parser.parse_args()
    config = store.load_config()
    target = store.select_target(config, "external-real-estate")
    if not target or target.get("base_url") != "http://127.0.0.1:8082":
        raise SystemExit("Expected the local estate target at 127.0.0.1:8082.")
    model = store.load_secrets()
    if "api.deepseek.com" not in model.get("api_url", "") or not model.get("api_key"):
        raise SystemExit("Configure the existing DeepSeek model credentials first.")
    directory = ROOT / ".runtime" / "realestate"
    directory.mkdir(parents=True, exist_ok=True)
    env_file = directory / "compose.env"
    if env_file.exists():
        if not args.local_development:
            raise SystemExit("Local estate configuration already exists; will not rotate it implicitly.")
        lines = env_file.read_text(encoding="utf-8").splitlines()
        updated = []
        found = False
        for line in lines:
            if line.startswith("ENVIRONMENT="):
                updated.append("ENVIRONMENT='development'")
                found = True
            else:
                updated.append(line)
        if not found:
            updated.append("ENVIRONMENT='development'")
        env_file.write_text("\n".join(updated) + "\n", encoding="utf-8")
        print("Set the loopback-only estate service to development mode for API testing.")
        print("The API key remains enabled; production browser-CSRF enforcement is disabled for this local-only target.")
        print("Compose env file: " + str(env_file))
        return 0
    key = secrets.token_urlsafe(36)
    values = {"API_ACCESS_KEY": key, "DEEPSEEK_API_KEY": model["api_key"],
              "DEFAULT_PROVIDER": "deepseek", "DEFAULT_MODEL": model["model"],
              "DEEPSEEK_MODEL": model["model"],
              "ENVIRONMENT": "development" if args.local_development else "production"}
    if any(any(token in value for token in ("\n", "\r", "'")) for value in values.values()):
        raise SystemExit("Unsupported characters in local model settings.")
    # Runtime output, excluded from Git. Single quotes avoid Compose expansion.
    with env_file.open("x", encoding="utf-8") as output:
        output.write("".join("%s='%s'\n" % item for item in values.items()))
    target["headers"] = dict(target.get("headers") or {}, **{"X-API-Key": key})
    store.save_config(config)
    print("Generated local Compose settings and matching private target credentials.")
    print("Model configuration source was read without modification.")
    print("Compose env file: " + str(env_file))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
