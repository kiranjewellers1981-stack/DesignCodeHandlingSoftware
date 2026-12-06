"""Pandas-free design library browser and editor."""

from html import escape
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


MANAGE_STATUSES = ("Active", "Inactive")
MANAGE_PAGE_SIZES = (10, 20)
FILTER_KEYS = ("manage_category_v2", "manage_status", "manage_page_size")
DEFAULT_FILTERS = (None, "All", MANAGE_PAGE_SIZES[0])


def _apply_filters():
    st.session_state["manage_applied_filters"] = tuple(st.session_state[key] for key in FILTER_KEYS)


def _reset_filters():
    for key, value in zip(FILTER_KEYS, DEFAULT_FILTERS):
        st.session_state[key] = value
    _apply_filters()


def _clear_details():
    for key in ("manage_reopen_id", "manage_gallery_image_id", "manage_confirm_delete_id",
                "manage_detail_notice", "manage_save_error"):
        st.session_state.pop(key, None)


def _select_gallery_image(image_id):
    st.session_state["manage_gallery_image_id"] = image_id


def _show_reference(image):
    image_path = str(image["image_path"])
    if image_path.startswith(("http://", "https://")) or Path(image_path).is_file():
        st.image(image_path, width="stretch")
    else:
        st.caption("Image file is missing.")


def _render_gallery(db, design_id, images):
    with st.container(border=True, key="manage_references"):
        count = len(images)
        st.markdown(
            f'<div class="manage-section-heading"><h4>Reference Images</h4>'
            f'<span>{count} reference {"image" if count == 1 else "images"}</span></div>',
            unsafe_allow_html=True,
        )
        if not images:
            st.info("No reference images available.")
            return

        image_ids = [image["id"] for image in images]
        selected = st.session_state.get("manage_gallery_image_id")
        index = image_ids.index(selected) if selected in image_ids else 0
        image = images[index]
        with st.expander("Reference photos", expanded=True):
            if count > 1:
                with st.container(key="manage_gallery"):
                    previous, preview, next_image = st.columns([1, 6, 1], vertical_alignment="center")
                    previous.button(":material/chevron_left:", help="Previous image", key="manage_gallery_previous",
                                    on_click=_select_gallery_image, args=(image_ids[(index - 1) % count],))
                    with preview:
                        _show_reference(image)
                    next_image.button(":material/chevron_right:", help="Next image", key="manage_gallery_next",
                                      on_click=_select_gallery_image, args=(image_ids[(index + 1) % count],))
                with st.container(key="manage_thumbnails", horizontal=True, horizontal_alignment="left", wrap=False):
                    for position, reference in enumerate(images):
                        active = "active" if position == index else "item"
                        with st.container(key=f"manage_thumb_{active}_{reference['id']}", width=72):
                            _show_reference(reference)
                            st.button(f"Show reference image {position + 1}", key=f"manage_thumb_button_{reference['id']}",
                                      on_click=_select_gallery_image, args=(reference["id"],))
            else:
                with st.container(key="manage_single_preview"):
                    _show_reference(image)

            if st.button("Remove image", icon=":material/delete:", key=f"delete_image_{image['id']}"):
                try:
                    db.execute("DELETE FROM design_images WHERE id = ? AND design_id = ?", (image["id"], design_id))
                    db.commit()
                    failures = _remove_files([image["image_path"]])
                    _notice("Image removed." + (" Could not remove file: " + ", ".join(failures) if failures else ""), bool(failures))
                    st.session_state["manage_reopen_id"] = design_id
                    st.rerun()
                except Exception as exc:
                    db.rollback()
                    st.error(f"Could not remove image: {exc}")


def _save_design(db, design_id, code, category_name, status, uploads):
    code, category_name = code.strip(), category_name.strip()
    if not code or not category_name:
        return "Design code and category are required."
    try:
        db.execute("INSERT OR IGNORE INTO categories(name) VALUES (?)", (category_name,))
        category_id = db.execute("SELECT id FROM categories WHERE name = ?", (category_name,)).fetchone()[0]
        db.execute("UPDATE designs SET design_code = ?, category_id = ?, status = ? WHERE id = ?",
                   (code, category_id, status.lower(), design_id))
        db.commit()
    except Exception as exc:
        db.rollback()
        return f"Could not save design: {exc}"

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
        st.session_state["manage_detail_notice"] = message + " Could not add: " + "; ".join(errors)
        st.session_state["manage_reopen_id"] = design_id
    else:
        _clear_details()
        _notice(message)
    st.rerun()


def _render_delete_design(selected):
    design_id = selected["id"]
    if st.button("Delete design", icon=":material/delete:", key=f"open_delete_design_{design_id}"):
        st.session_state["manage_confirm_delete_id"] = design_id
    if st.session_state.get("manage_confirm_delete_id") != design_id:
        return
    st.warning(f"Permanently delete {selected['design_code']} and all its reference images?")
    with st.container(key="manage_delete_actions"):
        confirm, cancel = st.columns(2)
        if cancel.button("Cancel", key=f"cancel_delete_{design_id}"):
            st.session_state.pop("manage_confirm_delete_id", None)
            st.rerun(scope="fragment")
        if confirm.button("Delete permanently", key=f"delete_design_{design_id}"):
            try:
                with closing(connect(initialize=False)) as deletion_db:
                    failures = _delete_design(deletion_db, design_id)
                _clear_details()
                _notice("Design deleted." + (" Could not remove files: " + ", ".join(failures) if failures else ""), bool(failures))
                st.rerun()
            except Exception as exc:
                st.error(f"Could not delete design: {exc}")


@st.dialog("Design Details", width="large", on_dismiss=_clear_details)
def _design_details(design_id, generation):
    # A dialog rerun can execute on a different Streamlit script thread.
    with closing(connect(initialize=False)) as db, st.container(key="manage_details_dialog"):
        selected = db.execute("""
            SELECT d.id, d.design_code, d.status, c.name AS category
            FROM designs d JOIN categories c ON c.id = d.category_id WHERE d.id = ?
        """, (design_id,)).fetchone()
        if not selected:
            st.info("This design is no longer available.")
            return
        images = db.execute("SELECT id, image_path FROM design_images WHERE design_id = ? ORDER BY id DESC",
                            (design_id,)).fetchall()

        with st.container(key="manage_details_body"):
            if notice := st.session_state.pop("manage_detail_notice", None):
                st.warning(notice)
            with st.container(border=True, key="manage_information"):
                st.markdown("#### Design Information")
                code = st.text_input("Design code", value=selected["design_code"], key=f"manage_code_{generation}")
                category_name = st.text_input("Category", value=selected["category"], key=f"manage_edit_category_{generation}")
                status = st.selectbox("Status", MANAGE_STATUSES, index=0 if selected["status"] == "active" else 1,
                                      key=f"manage_edit_status_{generation}")

            _render_gallery(db, design_id, images)
            uploads = st.file_uploader("Add reference images", type=["jpg", "jpeg", "png", "webp", "bmp"],
                                       accept_multiple_files=True, key=f"manage_upload_{design_id}_{generation}")
            if uploads:
                with st.container(key="manage_pending_previews", horizontal=True, wrap=False):
                    for upload in uploads:
                        with st.container(width=92):
                            try:
                                st.image(upload.getvalue(), width="stretch")
                            except (OSError, ValueError, st.errors.StreamlitAPIException):
                                pass
                            st.caption(upload.name)

            _render_delete_design(selected)
        with st.container(key="manage_save_action"):
            if error := st.session_state.pop("manage_save_error", None):
                st.error(error)
            submit = st.empty()
            if submit.button("Save changes", type="primary", icon=":material/save:",
                             key="manage_save", use_container_width=True):
                submit.button("Saving...", type="primary", key="manage_saving", disabled=True,
                              use_container_width=True)
                with st.spinner("Saving design and indexing images..."):
                    st.session_state["manage_save_error"] = _save_design(db, design_id, code, category_name, status, uploads)
                st.rerun(scope="fragment")


def _design_row(row):
    code, category, status, count = row["design_code"], row["category"], row["status"], row["image_count"]
    status_class = "active" if status == "active" else "inactive"
    with st.container(key=f"manage_entry_{row['id']}"):
        st.markdown(
            '<div class="manage-design-row" aria-hidden="true">'
            f'<span class="manage-row-identity"><strong>{escape(code)}</strong><small>{escape(category)}</small></span>'
            f'<span class="manage-status {status_class}">{escape(status.title())}</span>'
            f'<span class="manage-image-count"><span class="manage-symbol">image</span>{count}</span>'
            '<span class="manage-symbol">chevron_right</span></div>',
            unsafe_allow_html=True,
        )
        return st.button(f"{code}, {category}, {status.title()}, {count} reference images",
                         key=f"manage_row_{row['id']}", use_container_width=True)


def render_manage_designs(db):
    with st.container(key="manage_page_layout"):
        st.subheader("Manage designs", anchor=False)
        if notice := st.session_state.pop("manage_notice", None):
            (st.warning if notice[1] else st.success)(notice[0])
        search_text = st.text_input("Search design code", placeholder="Search by code",
                                    icon=":material/search:", key="manage_search")

        with st.container(key="manage_filter_card"), st.expander("Filters", expanded=True, icon=":material/filter_alt:"):
            categories = [row[0] for row in db.execute("SELECT name FROM categories ORDER BY name")]
            with st.form("manage_filter_form", border=False):
                with st.container(key="manage_filter_fields"):
                    category_col, status_col, page_size_col = st.columns(3, gap="small")
                    category_col.selectbox("Category", [None] + categories,
                                           format_func=lambda value: value if value is not None else "All categories",
                                           key=FILTER_KEYS[0])
                    status_col.selectbox("Status", ("All", *MANAGE_STATUSES), key=FILTER_KEYS[1])
                    page_size_col.selectbox("Rows per page", MANAGE_PAGE_SIZES, key=FILTER_KEYS[2])
                with st.container(key="manage_filter_actions"):
                    reset, apply = st.columns(2, gap="small")
                    reset.form_submit_button("Reset", icon=":material/restart_alt:", on_click=_reset_filters,
                                             use_container_width=True)
                    apply.form_submit_button("Apply Filters", icon=":material/filter_alt:", type="primary",
                                             on_click=_apply_filters, use_container_width=True)
        category, status, page_size = st.session_state.get("manage_applied_filters", DEFAULT_FILTERS)

        with st.container(key="manage_library_card"), st.expander("Design library", expanded=True, icon=":material/layers:"):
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
            opened_id = None
            if not rows:
                st.info("No designs match these filters.")
            else:
                st.caption("Select a design code to open it.")
                with st.container(key="manage_table"):
                    for row in rows[page * page_size:(page + 1) * page_size]:
                        if _design_row(row):
                            opened_id = row["id"]

            st.caption(f"Page {page + 1} of {total_pages} · {len(rows)} designs")
            with st.container(key="manage_pager"):
                previous, next_page = st.columns(2)
                if previous.button("Previous", disabled=page == 0, key="manage_previous", use_container_width=True):
                    st.session_state["manage_page"] = page - 1
                    st.rerun()
                if next_page.button("Next", disabled=page >= total_pages - 1, key="manage_next", use_container_width=True):
                    st.session_state["manage_page"] = page + 1
                    st.rerun()

        if opened_id is not None:
            _clear_details()
            st.session_state["manage_detail_generation"] = st.session_state.get("manage_detail_generation", 0) + 1
            _design_details(opened_id, st.session_state["manage_detail_generation"])
        elif (reopen_id := st.session_state.pop("manage_reopen_id", None)) is not None:
            _design_details(reopen_id, st.session_state["manage_detail_generation"])
