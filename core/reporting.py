# core/reporting.py
from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

from jinja2 import Environment, BaseLoader


@dataclass
class BuildResult:
    pdf_bytes: Optional[bytes]
    tex: str
    build_log: str


def render_template(template_str: str, context: dict) -> str:
    """
    Renderiza un template LaTeX usando Jinja2, evitando choques con LaTeX (p{#1}, {% ... %}, {# ... #}, etc.)

    - Variables:        {{ var }}
    - Bloques (si ocupas): ((% ... %))
    - Comentarios:      ((# ... #))

    Nota:
    Dejamos {{ }} intacto porque es cómodo para variables.
    Cambiamos delimitadores de bloques/comentarios para que LaTeX no rompa el parser.
    """
    env = Environment(
        loader=BaseLoader(),
        autoescape=False,
        block_start_string="((%",
        block_end_string="%))",
        comment_start_string="((#",
        comment_end_string="#))",
    )
    return env.from_string(template_str).render(**context)


def _run_pdflatex(workdir: Path, tex_filename: str = "report.tex") -> tuple[int, str]:
    """
    Ejecuta pdflatex en modo no interactivo.
    Devuelve (returncode, log_text).
    """
    cmd = [
        "pdflatex",
        "-interaction=nonstopmode",
        "-halt-on-error",
        tex_filename,
    ]
    proc = subprocess.run(
        cmd,
        cwd=str(workdir),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        shell=False,
    )
    return proc.returncode, proc.stdout


def compile_latex(tex_str: str, assets: Dict[str, bytes]) -> BuildResult:
    """
    Compila LaTeX a PDF con pdflatex, inyectando assets (png, etc.) en un directorio temporal.

    assets: dict nombre_archivo -> bytes
      Ej: {"safe_logo.png": b"...", "timeseries.png": b"...", "heatmap.png": b"..."}
    """
    log_lines = []

    with tempfile.TemporaryDirectory() as tmpdir:
        wd = Path(tmpdir)

        # 1) escribe assets
        for name, data in assets.items():
            try:
                (wd / name).write_bytes(data)
            except Exception as e:
                log_lines.append(f"[ASSET ERROR] {name}: {e}")

        # 2) escribe .tex
        tex_path = wd / "report.tex"
        try:
            tex_path.write_text(tex_str, encoding="utf-8")
        except Exception as e:
            return BuildResult(pdf_bytes=None, tex=tex_str, build_log="".join(log_lines) + f"\n[TEX WRITE ERROR] {e}")

        # 3) compila (2 pasadas para referencias como LastPage)
        rc1, out1 = _run_pdflatex(wd, "report.tex")
        log_lines.append("----- pdflatex pass 1 -----\n" + out1)

        rc2, out2 = _run_pdflatex(wd, "report.tex")
        log_lines.append("----- pdflatex pass 2 -----\n" + out2)

        pdf_path = wd / "report.pdf"
        if rc1 != 0 or rc2 != 0 or not pdf_path.exists():
            return BuildResult(
                pdf_bytes=None,
                tex=tex_str,
                build_log="\n".join(log_lines),
            )

        pdf_bytes = pdf_path.read_bytes()
        return BuildResult(
            pdf_bytes=pdf_bytes,
            tex=tex_str,
            build_log="\n".join(log_lines),
        )
