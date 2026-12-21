"""Build the static GitHub Pages browser-preview site directly from app/ sources.

Zero source files are duplicated in git: every push to main runs this script
to assemble _site/ from app/static/, app/defaults/taxonomy_v3_2_4.json,
app/defaults/exemplars/, and app/defaults/tutorial/.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.config import STATIC_DIR
from app.taxonomy import (
    blind_taxonomy_for_rater,
    extract_taxonomy_rules,
    load_default_taxonomy,
    serialize_taxonomy_rules,
)
from app.tutorial import (
    DEFAULT_EXEMPLARS_DIR,
    TUTORIAL_IMAGES_DIR,
    load_tutorial_manifest,
)

DEMO_CAMPAIGN_ID = "demo-rural-eu-v324"
DEMO_SAMPLE_SOURCE_IDS = (
    "TUT_01",  # Village lane & vernacular fabric (Panoramio)
    "TUT_02",  # 360-degree road corridor (Panoramax)
    "TUT_03",  # Elevated alpine valley vista (Flickr)
    "TUT_04",  # Active sheep grazing & dry-stone wall (Wikimedia Commons)
    "TUT_06",  # Orchard permanent crop & parcel fence (Eurostat LUCAS)
    "TUT_09",  # Coastal pier, lighthouse & seawall (Panoramio)
    "TUT_10",  # Wind turbine renewable energy (Flickr)
    "TUT_13",  # Rural stone church & cemetery (Wikimedia Commons)
    "TUT_15",  # Deteriorated overgrown barn (Eurostat LUCAS)
    "TUT_18",  # Outdoor close-up Stage-0 restricted mode (GBIF / iNaturalist)
)
SEED_SOURCE_IDS = ("TUT_01", "TUT_04", "TUT_10")

DEMO_META_TAGS = (
    '  <meta name="labeler-demo-mode" content="true">\n'
    '  <meta name="referrer" content="no-referrer">\n'
    '  <meta http-equiv="Content-Security-Policy" content="'
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; "
    "script-src 'self'; object-src 'none'; form-action 'self'; base-uri 'self'\">\n"
)


def _rewrite_html_for_static_pages(html: str) -> str:
    anchor = '  <meta name="color-scheme" content="light dark">\n'
    if anchor not in html:
        raise RuntimeError("Expected color-scheme meta tag not found in HTML template.")
    out = html.replace(anchor, anchor + DEMO_META_TAGS, 1)
    out = out.replace('href="/static/', 'href="./static/')
    out = out.replace('src="/static/', 'src="./static/')
    out = out.replace('href="/admin"', 'href="./admin.html"')
    out = out.replace('href="/"', 'href="./"')
    return out


def _tutorial_static_url(api_url: str) -> str:
    fname = Path(api_url).name
    return f"/tutorial/images/{fname}"


def _build_demo_bundle() -> dict[str, Any]:
    taxonomy = load_default_taxonomy()
    rules = extract_taxonomy_rules(taxonomy)
    exemplars = json.loads(
        (DEFAULT_EXEMPLARS_DIR / "manifest.json").read_text(encoding="utf-8")
    )
    tut_manifest = load_tutorial_manifest()
    raw_items = tut_manifest.get("items") or []
    by_id = {str(it["image_id"]): it for it in raw_items}

    tutorial_items = [
        {**it, "url": _tutorial_static_url(str(it["url"]))} for it in raw_items
    ]
    demo_images: list[dict[str, Any]] = []
    seed_annotations: list[dict[str, Any]] = []
    seed_timestamps = (
        "2026-12-16T10:12:00+00:00",
        "2026-12-17T14:25:00+00:00",
        "2026-12-18T09:40:00+00:00",
    )

    for seq, src_id in enumerate(DEMO_SAMPLE_SOURCE_IDS, start=1):
        src = by_id.get(src_id)
        if src is None:
            raise RuntimeError(f"Missing tutorial source item {src_id} for demo build.")
        blind_id = f"DEMO_{seq:02d}"
        image_id = f"{DEMO_CAMPAIGN_ID}__{blind_id}"
        demo_images.append(
            {
                "image_id": image_id,
                "seq": seq,
                "blind_id": blind_id,
                "batch": 1,
                "license_info": src.get("license_info") or "",
                "url": _tutorial_static_url(str(src["url"])),
            }
        )
        if src_id in SEED_SOURCE_IDS:
            ann = src["annotation"]
            ts = seed_timestamps[SEED_SOURCE_IDS.index(src_id)]
            seed_annotations.append(
                {
                    "image_id": image_id,
                    "blind_id": blind_id,
                    "status": "submitted",
                    "stage0_usability": ann["stage0_usability"],
                    "stage0_viewpoint": ann.get("stage0_viewpoint"),
                    "labels": ann.get("labels") or {},
                    "dominant_code": ann.get("dominant_code"),
                    "dominant_tie": ann.get("dominant_tie", False),
                    "flagged_uncertain": bool(ann.get("flagged_uncertain", False)),
                    "unmapped_feature": bool(ann.get("unmapped_feature", False)),
                    "historic_or_archival_photo": bool(
                        ann.get("historic_or_archival_photo", False)
                    ),
                    "notes": "",
                    "elapsed_ms": 34_000 + seq * 3_500,
                    "revision": 1,
                    "created_at": ts,
                    "updated_at": ts,
                }
            )

    return {
        "campaign": {
            "id": DEMO_CAMPAIGN_ID,
            "name": "Rural Europe Preview (10 sample images)",
            "description": (
                "Interactive browser preview showcasing the GRANULAR Taxonomy v3.2.4 "
                "workspace with 10 open-licensed European rural photos."
            ),
            "default_batch_size": len(demo_images),
            "lease_ttl_hours": 72,
        },
        "taxonomy": blind_taxonomy_for_rater(taxonomy),
        "taxonomy_rules": serialize_taxonomy_rules(rules),
        "exemplars": exemplars,
        "demo_images": demo_images,
        "tutorial_items": tutorial_items,
        "seed": {
            "session": {
                "session_id": "00000000000000000000000000000001",
                "campaign_id": DEMO_CAMPAIGN_ID,
                "labeler_key": "sample reviewer",
                "labeler_name": "Sample Reviewer",
                "attempt_no": 1,
                "started_at": seed_timestamps[0],
                "last_activity_at": seed_timestamps[-1],
            },
            "annotations": seed_annotations,
        },
    }


def _collect_exemplar_filenames(manifest: dict[str, Any]) -> set[str]:
    names: set[str] = set()

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            fn = obj.get("filename")
            if isinstance(fn, str) and fn:
                names.add(fn)
            for val in obj.values():
                walk(val)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(manifest)
    return names


def _verify_built_assets(out_dir: Path, bundle: dict[str, Any]) -> None:
    missing: list[str] = []
    for rel in (
        "index.html",
        "admin.html",
        ".nojekyll",
        "demo-bundle.json",
        "static/app.js",
        "static/demo_store.js",
        "static/demo_backend.js",
        "static/demo_admin.js",
    ):
        if not (out_dir / rel).is_file():
            missing.append(rel)
    for item in [*bundle["demo_images"], *bundle["tutorial_items"]]:
        rel = str(item["url"]).lstrip("/")
        if not (out_dir / rel).is_file():
            missing.append(rel)
    for fname in sorted(_collect_exemplar_filenames(bundle["exemplars"])):
        rel = f"exemplars/{fname}"
        if not (out_dir / rel).is_file():
            missing.append(rel)
    if missing:
        raise RuntimeError(
            f"Static demo build missing {len(missing)} assets: {missing[:10]}"
        )


def build_demo_site(out_dir: Path) -> dict[str, Any]:
    out_dir = out_dir.resolve()
    if out_dir == REPO_ROOT or REPO_ROOT.is_relative_to(out_dir):
        raise ValueError(f"Refusing to overwrite repository directory: {out_dir}")
    marker = out_dir / ".rural-labeler-build"
    if out_dir.exists() and any(out_dir.iterdir()):
        if not marker.is_file() or marker.read_text() != "generated preview":
            raise ValueError(f"Refusing to overwrite an unrelated directory: {out_dir}")
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    marker.write_text("generated preview")

    static_dst = out_dir / "static"
    static_dst.mkdir(parents=True, exist_ok=True)
    for src in STATIC_DIR.iterdir():
        if (
            not src.is_file()
            or src.name.startswith(".")
            or src.name in ("index.html", "admin.html")
        ):
            continue
        shutil.copy2(src, static_dst / src.name)

    for html_name in ("index.html", "admin.html"):
        raw_html = (STATIC_DIR / html_name).read_text(encoding="utf-8")
        (out_dir / html_name).write_text(
            _rewrite_html_for_static_pages(raw_html), encoding="utf-8"
        )

    shutil.copytree(
        DEFAULT_EXEMPLARS_DIR,
        out_dir / "exemplars",
        ignore=shutil.ignore_patterns(".*", "manifest.json"),
    )
    shutil.copytree(
        TUTORIAL_IMAGES_DIR,
        out_dir / "tutorial" / "images",
        ignore=shutil.ignore_patterns(".*"),
    )

    bundle = _build_demo_bundle()
    (out_dir / "demo-bundle.json").write_text(
        json.dumps(bundle, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    _verify_built_assets(out_dir, bundle)
    return bundle


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build the static GitHub Pages browser preview site."
    )
    parser.add_argument(
        "--out-dir",
        default=str(REPO_ROOT / "_site"),
        help="Target output directory (default: ./_site)",
    )
    args = parser.parse_args()
    out_dir = Path(args.out_dir)
    bundle = build_demo_site(out_dir)
    sys.stdout.write(
        f"Built static preview site in {out_dir} "
        f"({len(bundle['demo_images'])} sample images, "
        f"{len(bundle['tutorial_items'])} tutorial items, "
        f"{len(_collect_exemplar_filenames(bundle['exemplars']))} exemplars).\n"
    )


if __name__ == "__main__":
    main()
