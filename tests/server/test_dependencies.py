import ast
from pathlib import Path
import sys

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


SERVER = Path(__file__).resolve().parents[2] / "server"
# Installed with the voice engines by Setup / Settings > Qwen3.
ENGINE_IMPORTS = {"torch", "kokoro", "huggingface_hub", "librosa", "sox", "faster_qwen3_tts"}
IMPORT_TO_PACKAGE = {"yaml": "pyyaml", "python_multipart": "python-multipart"}


def requirements():
    lines = (SERVER / "requirements.txt").read_text(encoding="utf-8").splitlines()
    specs = [line.partition("#")[0].strip() for line in lines]
    return {canonicalize_name(Requirement(spec).name) for spec in specs if spec}


def test_multipart_is_declared():
    # FastAPI checks this while registering Form/File routes. There is no
    # explicit import in the app for the AST scan to find.
    assert "python-multipart" in requirements()


def test_server_imports_are_declared():
    declared = requirements()
    missing = []
    for path in SERVER.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level:
                names = [node.module]
            else:
                continue
            for name in names:
                root = name.split(".")[0]
                if root == "server" or root in sys.stdlib_module_names or root in ENGINE_IMPORTS:
                    continue
                package = canonicalize_name(IMPORT_TO_PACKAGE.get(root, root))
                if package not in declared:
                    missing.append(f"{path.relative_to(SERVER)}:{node.lineno} imports {root} ({package})")
    assert not missing, "\n".join(missing)
