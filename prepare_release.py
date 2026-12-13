"""Build a self-contained Amvera source archive from the two checkouts."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

root = Path(__file__).resolve().parent
web = root.parent / "afina_note_front" / "out"


def package():
    if not (web / "index.html").is_file():
        raise SystemExit("Run npm run build in afina_note_front first")
    files = [
        "Dockerfile",
        ".dockerignore",
        "amvera.yaml",
        "requirements.txt",
        "certs/root.crt",
        "alembic.ini",
        "migrations/env.py",
        "migrations/script.py.mako",
    ]
    files.extend(
        p.relative_to(root)
        for folder in ("app", "migrations/versions")
        for p in (root / folder).glob("*.py")
    )
    target = root / "afinanote-amvera.zip"
    with ZipFile(target, "w", ZIP_DEFLATED) as archive:
        for name in files:
            archive.write(root / name, name)
        for file in web.rglob("*"):
            if (
                file.is_file()
                and not file.is_symlink()
                and not file.name.startswith(".env")
            ):
                archive.write(file, Path("web") / file.relative_to(web))
    with ZipFile(target) as archive:
        if archive.testzip() or "web/index.html" not in archive.namelist():
            raise SystemExit("Invalid release archive")
    print(target)


if __name__ == "__main__":
    package()
