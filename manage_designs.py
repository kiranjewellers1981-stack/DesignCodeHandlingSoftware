"""Pandas-free design library browser and editor."""

from pathlib import Path
from contextlib import closing
import sqlite3
import re
from urllib.parse import urlsplit

import cloudinary.uploader
import streamlit as st

from services.search_service import register_image
from database.connection import connect


def _remove_files(paths):
    """Only remove files inside the application's reference image directory."""
    image_root = Path("data/images").resolve()
    failures = []
    for raw_path in paths:
        if str(raw_path).startswith(("http://", "https://")):
            # Cloudinary assets are retained until a public ID is available;
            # deleting the database row must not attempt local-file removal.
            continue
        path = Path(raw_path).resolve()
        if not path.is_relative_to(image_root) or path == image_root:
            failures.append(str(raw_path))
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError:
            failures.append(str(raw_path))
    return failures


def _notice(message, warning=False):
    st.session_state["manage_notice"] = (message, warning)


def _delete_design(db, design_id):
    """Keep image references available for retry until cloud cleanup succeeds."""
    try:
        # Lock the parent against new image references while collecting its assets.
        if isinstance(db, sqlite3.Connection):
            db.execute("BEGIN IMMEDIATE")
        else:
            db.execute("SELECT id FROM designs WHERE id = ? FOR UPDATE", (design_id,)).fetchone()
        images = db.execute("SELECT image_path, image_hash FROM design_images WHERE design_id = ?",
                            (design_id,)).fetchall()
        local_paths = []
        public_ids = set()
        for image in images:
            path = image["image_path"]
            if not path.startswith(("https://", "http://")):
                local_paths.append(path)
                continue
            url = urlsplit(path)
            cloud = st.secrets["CLOUDINARY_CLOUD_NAME"]
            digest = image["image_hash"]
            public_id = f"jewellery-designs/{digest}"
            if (url.hostname != "res.cloudinary.com" or not re.fullmatch(r"[0-9a-f]{64}", digest)
                    or not re.fullmatch(rf"/{re.escape(cloud)}/image/upload/(?:v\d+/)?{public_id}(?:\.\w+)?", url.path)):
                raise ValueError("Cannot verify the Cloudinary asset for this design; deletion stopped.")
            public_ids.add(public_id)
        db.execute("UPDATE search_history SET selected_design_id = NULL WHERE selected_design_id = ?", (design_id,))
        db.execute("DELETE FROM designs WHERE id = ?", (design_id,))
        for public_id in public_ids:
            result = cloudinary.uploader.destroy(
                public_id, resource_type="image", invalidate=True,
                cloud_name=st.secrets["CLOUDINARY_CLOUD_NAME"],
                api_key=st.secrets["CLOUDINARY_API_KEY"], api_secret=st.secrets["CLOUDINARY_API_SECRET"],
            )
            if result.get("result") not in ("ok", "not found"):
                raise RuntimeError("Cloudinary did not confirm deletion. Retry deleting the design.")
        db.commit()
    except Exception:
        db.rollback()
        raise
    return _remove_files(local_paths)


def render_manage_designs(db):
    st.markdown("#### Manage designs")
    if notice := st.session_state.pop("manage_notice", None):
        (st.warning if notice[1] else st.success)(notice[0])

    search_text = st.text_input("Search design code", placeholder="Search by code", key="manage_search")
    with st.expander("Filters and page size"):
        category_col, status_col, page_size_col = st.columns(3, gap="small")
        with category_col:
            categories = [row[0] for row in db.execute("SELECT name FROM categories ORDER BY name")]
            category = st.selectbox("Category", [None] + categories,
                format_func=lambda value: value if value is not None else "All categories", key="manage_category_v2")
        with status_col:
            status = st.selectbox("Status", ["All", "Active", "Inactive"], key="manage_status")
        with page_size_col:
            page_size = st.selectbox("Rows per page", [10, 20], key="manage_page_size")

    with st.expander("Design library", expanded=not bool(st.session_state.get("manage_selected_id"))):

        rows = db.execute("""
            SELECT d.id, d.design_code, c.name AS category, d.status, COUNT(i.id) AS image_count
            FROM designs d JOIN categories c ON c.id = d.category_id
            LEFT JOIN design_images i ON i.design_id = d.id
            WHERE (? = '' OR d.design_code LIKE ?)
              AND (CAST(? AS TEXT) IS NULL OR c.name = CAST(? AS TEXT))
              AND (CAST(? AS TEXT) = 'All' OR d.status = LOWER(CAST(? AS TEXT)))
            GROUP BY d.id, d.design_code, c.name, d.status
            ORDER BY d.created_at DESC, d.id DESC
        """, (search_text.strip(), f"%{search_text.strip()}%", category, category, status, status)).fetchall()

        filter_key = (search_text, category, status, page_size)
        if st.session_state.get("manage_filters") != filter_key:
            st.session_state["manage_filters"] = filter_key
            st.session_state["manage_page"] = 0
        total_pages = max(1, (len(rows) + page_size - 1) // page_size)
        page = min(st.session_state.get("manage_page", 0), total_pages - 1)
        st.session_state["manage_page"] = page
        selected_id = st.session_state.get("manage_selected_id")

        if not rows:
            st.info("No designs match these filters.")
        else:
            st.caption("Select a design code to open it.")
            with st.container(key="manage_table"):
                headings = ("Design code", "Category", "Status", "Images")
                with st.container(key="manage_headings"):
                    for cell, heading in zip(st.columns(4), headings):
                        cell.markdown(f"**{heading}**")
                for row in rows[page * page_size:(page + 1) * page_size]:
                    code_cell, category_cell, status_cell, count_cell = st.columns(4, vertical_alignment="center")
                    if code_cell.button(row["design_code"], key=f"manage_row_{row['id']}",
                                        type="primary" if row["id"] == selected_id else "secondary",
                                        use_container_width=True):
                        st.session_state["manage_selected_id"] = row["id"]
                        st.session_state.pop("manage_confirm_delete_id", None)
                        st.rerun()
                    category_cell.text(row["category"])
                    status_cell.text(row["status"].title())
                    count_cell.text(str(row["image_count"]))

        st.caption(f"Page {page + 1} of {total_pages} · {len(rows)} designs")
        with st.container(key="manage_pager"):
            nav = st.columns(2)
        if nav[0].button("Previous", disabled=page == 0, key="manage_previous", use_container_width=True):
            st.session_state["manage_page"] = page - 1
            st.rerun()
        if nav[1].button("Next", disabled=page >= total_pages - 1, key="manage_next", use_container_width=True):
            st.session_state["manage_page"] = page + 1
            st.rerun()

    if selected_id is None:
        return
    with st.container(key="manage_workspace"):
        details_pane, images_pane = st.columns([3, 2], gap="medium")
    with details_pane:
        selected = db.execute("""
            SELECT d.id, d.design_code, d.status, c.name AS category
            FROM designs d JOIN categories c ON c.id = d.category_id WHERE d.id = ?
        """, (selected_id,)).fetchone()
        if not selected:
            st.markdown("#### Design details")
            st.info("Select a design from the library to see its details.")
            with images_pane:
                st.markdown("#### Images")
                st.caption("Select a design to view its reference images.")
            return

        images = db.execute("SELECT id, image_path FROM design_images WHERE design_id = ? ORDER BY id DESC",
                            (selected_id,)).fetchall()

        title_col, delete_col = st.columns([5, 1], vertical_alignment="center", gap="small")
        title_col.markdown("#### Design details")
        if delete_col.button("🗑", key=f"open_delete_design_{selected_id}",
                             help=f"Delete design {selected['design_code']}"):
            st.session_state["manage_confirm_delete_id"] = selected_id

        if st.session_state.get("manage_confirm_delete_id") == selected_id:
            st.warning(f"Permanently delete {selected['design_code']} and all its reference images?")
            confirm_col, cancel_col = st.columns(2)
            if cancel_col.button("Cancel", key=f"cancel_delete_{selected_id}"):
                st.session_state.pop("manage_confirm_delete_id", None)
                st.rerun()
            if confirm_col.button("Delete permanently", key=f"delete_design_{selected_id}"):
                try:
                    with closing(connect(initialize=False)) as deletion_db:
                        failures = _delete_design(deletion_db, selected_id)
                    st.session_state.pop("manage_selected_id", None)
                    st.session_state.pop("manage_confirm_delete_id", None)
                    _notice("Design deleted." + (" Could not remove files: " + ", ".join(failures) if failures else ""), bool(failures))
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not delete design: {exc}")
        st.caption(f"Editing {selected['design_code']}")
        with st.form(f"edit_design_{selected_id}"):
            code = st.text_input("Design code", value=selected["design_code"])
            category_name = st.text_input("Category", value=selected["category"])
            edited_status = st.selectbox("Status", ["Active", "Inactive"],
                index=0 if selected["status"] == "active" else 1)
            uploads = st.file_uploader("Add reference images", type=["jpg", "jpeg", "png", "webp", "bmp"],
                accept_multiple_files=True, key=f"manage_upload_{selected_id}")
            save = st.form_submit_button("Save changes", type="primary", use_container_width=True)

        if save:
            code, category_name = code.strip(), category_name.strip()
            if not code or not category_name:
                st.error("Design code and category are required.")
            else:
                try:
                    db.execute("INSERT OR IGNORE INTO categories(name) VALUES (?)", (category_name,))
                    category_id = db.execute("SELECT id FROM categories WHERE name = ?", (category_name,)).fetchone()[0]
                    db.execute("UPDATE designs SET design_code = ?, category_id = ?, status = ? WHERE id = ?",
                               (code, category_id, edited_status.lower(), selected_id))
                    db.commit()
                except Exception as exc:
                    db.rollback()
                    st.error(f"Could not save design: {exc}")
                else:
                    added = duplicates = 0
                    errors = []
                    for upload in uploads:
                        try:
                            _, created = register_image(db, code, category_name, upload.getvalue())
                            added += int(created)
                            duplicates += int(not created)
                        except Exception as exc:
                            db.rollback()
                            errors.append(f"{upload.name}: {exc}")
                    message = f"Design saved. Added {added} image(s); skipped {duplicates} duplicate(s)."
                    if errors:
                        message += " Could not add: " + "; ".join(errors)
                    _notice(message, bool(errors))
                    st.rerun()

    with images_pane:
        st.markdown("#### Images")
        st.caption(f"{len(images)} reference image(s)")
        if not images:
            st.info("No images yet. Add reference images in the design details.")
        else:
            with st.expander("Reference photos", expanded=True):
                for image in images:
                    with st.container(border=True):
                        image_path = str(image["image_path"])
                        if image_path.startswith(("http://", "https://")) or Path(image_path).is_file():
                            st.image(image_path, use_container_width=True)
                        else:
                            st.warning("Image file is missing.")
                        label_col, delete_col = st.columns([3, 1], vertical_alignment="center", gap="small")
                        label_col.caption(f"Image #{image['id']}")
                        if delete_col.button("🗑", key=f"delete_image_{image['id']}",
                                             help=f"Delete image #{image['id']}"):
                            try:
                                db.execute("DELETE FROM design_images WHERE id = ? AND design_id = ?", (image["id"], selected_id))
                                db.commit()
                                failures = _remove_files([image["image_path"]])
                                _notice("Image removed." + (" Could not remove file: " + ", ".join(failures) if failures else ""), bool(failures))
                                st.rerun()
                            except Exception as exc:
                                db.rollback()
                                st.error(f"Could not delete image: {exc}")
