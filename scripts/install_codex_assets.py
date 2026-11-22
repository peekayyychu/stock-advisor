import argparse
import json
from os import W_OK, access
from pathlib import Path
from shutil import copy2, copytree
from tempfile import TemporaryDirectory, mkdtemp


PM_SKILLS = {
    "discovery-interview-prep",
    "jobs-to-be-done",
    "prioritization-advisor",
    "problem-statement",
    "proto-persona",
    "user-story",
    "workshop-facilitation",
}


def replace_file(path, contents):
    with TemporaryDirectory(dir=path.parent) as temporary:
        replacement = Path(temporary) / path.name
        replacement.write_bytes(contents)
        replacement.replace(path)


def curate_assets(root, retired_names, agents):
    skill_target = root / ".agents" / "skills"
    agent_target = root / ".codex" / "agents"
    retired = [
        path for path in sorted(skill_target.iterdir())
        if path.name in retired_names and (path / "SKILL.md").is_file()
    ]
    changed_roles = []
    for source in agents:
        destination = agent_target / source.name
        if destination.is_file() and source.read_bytes() != destination.read_bytes():
            changed_roles.append((source, destination))

    lock_path = root / "skills-lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8")) if lock_path.is_file() else None
    lock_skills = lock.get("skills", {}) if lock is not None else {}
    removed_lock_entries = retired_names.intersection(lock_skills)
    if not retired and not changed_roles and not removed_lock_entries:
        print("The project skills and roles are already curated.")
        return

    for target, has_changes in (
        (skill_target, bool(retired)),
        (agent_target, bool(changed_roles)),
        (root, bool(removed_lock_entries)),
    ):
        if has_changes and not access(target, W_OK):
            raise PermissionError(f"The project directory is read-only: {target}")

    archive_root = root / ".codex-assets-archive"
    archive_root.mkdir(exist_ok=True)
    archive = Path(mkdtemp(prefix="curation-", dir=archive_root))
    print(f"Saving backups in {archive.relative_to(root)}")
    for source, destination in changed_roles:
        backup = archive / destination.relative_to(root)
        backup.parent.mkdir(parents=True, exist_ok=True)
        copy2(destination, backup)
        replace_file(destination, source.read_bytes())

    for skill in retired:
        backup = archive / skill.relative_to(root)
        backup.parent.mkdir(parents=True, exist_ok=True)
        skill.rename(backup)

    if removed_lock_entries:
        copy2(lock_path, archive / lock_path.name)
        for name in removed_lock_entries:
            del lock_skills[name]
        replace_file(lock_path, (json.dumps(lock, indent=2) + "\n").encode("utf-8"))

    print(f"Archived {len(retired)} skills and updated {len(changed_roles)} installed roles.")


def install_assets(root, curate=False):
    skill_source = root / "pm-skills-codex" / ".agents" / "skills"
    agent_source = root / "codex-agents"
    skill_target = root / ".agents" / "skills"
    agent_target = root / ".codex" / "agents"
    bundled_skills = {
        path.name: path for path in skill_source.glob("*") if (path / "SKILL.md").is_file()
    }
    missing_skills = sorted(
        name for name in PM_SKILLS - bundled_skills.keys()
        if not (skill_target / name / "SKILL.md").is_file()
    )
    agents = sorted(agent_source.glob("*.toml"))
    if missing_skills:
        raise ValueError(f"PM skills missing from the project and the bundle: {', '.join(missing_skills)}.")
    if not agents:
        raise ValueError(f"No agent TOML files found in {agent_source}.")

    skill_target.mkdir(parents=True, exist_ok=True)
    agent_target.mkdir(parents=True, exist_ok=True)

    if curate:
        retired_names = (bundled_skills.keys() - PM_SKILLS) | {"find-skills"}
        curate_assets(root, retired_names, agents)

    skills = [bundled_skills[name] for name in sorted(PM_SKILLS & bundled_skills.keys())]
    for sources, target in ((skills, skill_target), (agents, agent_target)):
        if not sources:
            continue
        installed = 0
        for source in sources:
            destination = target / source.name
            try:
                if source.is_dir():
                    copytree(source, destination)
                else:
                    contents = source.read_bytes()
                    with destination.open("xb") as output:
                        output.write(contents)
            except FileExistsError:
                print(f"Kept existing {destination.relative_to(root)}")
                continue
            installed += 1
        print(f"Installed {installed} of {len(sources)} into {target.relative_to(root)}")


def main():
    parser = argparse.ArgumentParser(description="Install project-local Codex skills and roles.")
    parser.add_argument(
        "--curate",
        action="store_true",
        help="Archive retired skills and update the installed project roles.",
    )
    args = parser.parse_args()
    try:
        install_assets(Path(__file__).resolve().parents[1], curate=args.curate)
    except (OSError, ValueError) as error:
        raise SystemExit(f"Could not install project Codex assets: {error}") from error


if __name__ == "__main__":
    main()
