import html
from pathlib import Path
import streamlit as st
from database.connection import connect
from services.search_service import register_image, search

st.set_page_config(page_title="Jewellery Design Finder", layout="wide")
db = connect()
st.markdown(
    """
    <style>
    .block-container { max-width: 1440px; padding: 2.2rem 4rem 4rem; }
    .hero { padding: 0.3rem 0 1.6rem; }
    .hero h1 { margin: 0; letter-spacing: -0.04em; font-size: clamp(2rem, 4vw, 3.2rem); }
    .hero p { color: #6b7280; margin: .45rem 0 0; font-size: 1rem; }
    .eyebrow { color: #9a6b24; font-size: .75rem; font-weight: 700; letter-spacing: .14em; text-transform: uppercase; }
    .section-note { color: #6b7280; margin-top: -.55rem; margin-bottom: 1.25rem; }
    .result-card { background: #fffaf2; border: 1px solid #eadcc8; border-radius: 14px; padding: 1rem; margin: .8rem 0; }
    .design-table { width: 100%; border-collapse: separate; border-spacing: 0; overflow: hidden; border: 1px solid #eadcc8; border-radius: 12px; }
    .design-table th { background: #fff7e9; color: #765522; font-size: .78rem; text-transform: uppercase; letter-spacing: .05em; text-align: left; }
    .design-table th, .design-table td { padding: .75rem .9rem; border-bottom: 1px solid #f0e6d8; }
    .design-table tr:last-child td { border-bottom: 0; }
    [data-testid="stMetric"] { background: #fffaf2; border: 1px solid #eadcc8; border-radius: 14px; padding: 1rem; }
    @media (max-width: 768px) {
      .block-container { padding: 1.2rem 1rem 2.5rem; }
      .hero { padding-bottom: 1rem; }
      .stTabs [data-baseweb="tab-list"] { gap: 0; overflow-x: auto; }
      .stTabs [data-baseweb="tab"] { padding: .7rem .8rem; white-space: nowrap; }
      .design-table { font-size: .85rem; }
      .design-table th, .design-table td { padding: .6rem; }
    }
    </style>
    <div class="hero">
      <div class="eyebrow">Local visual search workspace</div>
      <h1>Jewellery Design Finder</h1>
      <p>Find matching registered designs from product photographs using traditional computer vision.</p>
    </div>
    """,
    unsafe_allow_html=True,
)
tab_search, tab_register, tab_manage, tab_dashboard = st.tabs(
    ["Search Design", "Register Design", "Manage Designs", "Dashboard"]
)

with tab_register:
    st.markdown("<div class='eyebrow'>Reference library</div>", unsafe_allow_html=True)
    st.subheader("Register a design")
    st.markdown("<div class='section-note'>Add a reference photograph to make a design searchable.</div>", unsafe_allow_html=True)
    register_left, register_right = st.columns([1, 1.35], gap="large")
    with register_left:
        code = st.text_input("Design code", placeholder="e.g. RING1001")
        category = st.text_input("Category", "Rings")
    with register_right:
        upload = st.file_uploader("Reference image", type=["jpg", "jpeg", "png", "webp", "bmp"], key="register")
        if upload:
            st.image(upload, caption="Reference preview", width=260)
    if st.button("Register image", type="primary"):
        if not code or not upload:
            st.error("Design code and image are required.")
        else:
            try:
                _, created = register_image(db, code.strip(), category.strip(), upload.getvalue())
                st.success("Reference image registered." if created else "Exact duplicate image skipped.")
            except Exception as exc:
                st.error(str(exc))

with tab_search:
    st.markdown("<div class='eyebrow'>Visual matching</div>", unsafe_allow_html=True)
    left, middle, right = st.columns([1, 1, 1.45], gap="large")
    with left:
        st.subheader("Find an existing design")
        st.markdown("<div class='section-note'>Set your filters, upload a product image, and compare the strongest matches.</div>", unsafe_allow_html=True)
        search_categories = ["All categories"] + [
            row[0] for row in db.execute("SELECT name FROM categories ORDER BY name").fetchall()
        ]
        selected_category = st.selectbox("Category", search_categories, key="search_category")
        category_filter = None if selected_category == "All categories" else selected_category
        algorithm = st.selectbox("Algorithm", ["SIFT", "ORB", "AKAZE"])
        score_threshold = st.selectbox(
            "Minimum retrieval score",
            [100, 80, 60, 40, 20, 0],
            index=2,
            format_func=lambda value: f"{value}% and above" if value else "Any score",
            help="Only results at or above this retrieval score will be displayed.",
        )
        query = st.file_uploader("New product image", type=["jpg", "jpeg", "png", "webp", "bmp"], key="query")
        search_clicked = st.button("Search", type="primary", use_container_width=True)

    with middle:
        st.subheader("Uploaded image")
        if query:
            st.image(query, use_container_width=True)
            st.caption("Query image used for matching")
        else:
            st.info("Upload an image to preview it here.")

    with right:
        st.subheader("Search results")
        if search_clicked:
            if not query:
                st.warning("Upload a product image to search.")
            else:
                try:
                    results = search(db, query.getvalue(), category_filter, algorithm)
                    results = [result for result in results if result["score"] >= score_threshold]
                    if not results:
                        st.warning(f"No results reached the {score_threshold}% minimum retrieval score.")
                    for result in results:
                        with st.container(border=True):
                            st.metric(result["design_code"], f'{result["score"]:.2f} retrieval score')
                            st.caption(f'{result["category"]} · {result["valid_matches"]} valid feature matches')
                            st.image(result["image_path"], width=240)
                except Exception as exc:
                    st.error(str(exc))
        else:
            st.info("Your matching designs will appear here after you run a search.")

with tab_manage:
    st.markdown("<div class='eyebrow'>Reference library</div>", unsafe_allow_html=True)
    st.subheader("Registered designs")
    st.caption("Search, filter, and edit registered design details. Set a design to Inactive to hide it from searches.")

    manage_left, manage_middle, manage_right = st.columns([1, 1.5, 1])
    with manage_left:
        manage_search = st.text_input("Search design code", placeholder="e.g. RING1001", key="manage_search")
    with manage_middle:
        category_options = ["All categories"] + [
            row[0] for row in db.execute("SELECT name FROM categories ORDER BY name").fetchall()
        ]
        manage_category = st.selectbox("Category", category_options, key="manage_category")
    with manage_right:
        manage_status = st.selectbox("Status", ["All", "Active", "Inactive"], key="manage_status")

    query = """
        SELECT d.id, d.design_code, c.name AS category, d.status,
               COUNT(i.id) AS image_count, MAX(i.image_path) AS image_path
        FROM designs d
        JOIN categories c ON c.id = d.category_id
        LEFT JOIN design_images i ON i.design_id = d.id
        WHERE (? = '' OR d.design_code LIKE ?)
          AND (? = 'All categories' OR c.name = ?)
          AND (? = 'All' OR d.status = LOWER(?))
        GROUP BY d.id, d.design_code, c.name, d.status
        ORDER BY d.created_at DESC, d.id DESC
    """
    search_text = f"%{manage_search.strip()}%"
    rows = db.execute(
        query,
        (manage_search.strip(), search_text, manage_category, manage_category, manage_status, manage_status),
    ).fetchall()

    if not rows:
        st.info("No registered designs match the selected filters.")
    else:
        table_rows = [
            {
                "ID": row["id"],
                "Design code": row["design_code"],
                "Category": row["category"],
                "Status": row["status"].title(),
                "Images": row["image_count"],
            }
            for row in rows
        ]
        table_header = "".join(f"<th>{html.escape(column)}</th>" for column in table_rows[0])
        table_body = "".join(
            "<tr>" + "".join(f"<td>{html.escape(str(value))}</td>" for value in row.values()) + "</tr>"
            for row in table_rows
        )
        st.markdown(
            f"<div style='overflow-x:auto'><table class='design-table'><thead><tr>{table_header}</tr></thead>"
            f"<tbody>{table_body}</tbody></table></div>",
            unsafe_allow_html=True,
        )
        selected_id = st.selectbox(
            "Edit / preview design",
            [row["id"] for row in rows],
            format_func=lambda design_id: next(
                row["design_code"] for row in rows if row["id"] == design_id
            ),
            key="edit_design",
        )
        selected_row = next(row for row in rows if row["id"] == selected_id)
        with st.form("edit_design_form"):
            edited_code = st.text_input("Design code", value=selected_row["design_code"])
            edited_category = st.text_input("Category", value=selected_row["category"])
            edited_status = st.selectbox(
                "Status", ["Active", "Inactive"], index=0 if selected_row["status"] == "active" else 1
            )
            additional_images = st.file_uploader(
                "Add more product images",
                type=["jpg", "jpeg", "png", "webp", "bmp"],
                accept_multiple_files=True,
                key="additional_design_images",
                help="Add front, side, angled, or different-background photos for this product.",
            )
            save_changes = st.form_submit_button("Save changes", type="primary")

        if save_changes:
            try:
                code = edited_code.strip()
                category_name = edited_category.strip()
                if not code or not category_name:
                    raise ValueError("Design code and category are required.")
                db.execute("INSERT OR IGNORE INTO categories(name) VALUES (?)", (category_name,))
                category_id = db.execute(
                    "SELECT id FROM categories WHERE name = ?", (category_name,)
                ).fetchone()[0]
                db.execute(
                    "UPDATE designs SET design_code = ?, category_id = ?, status = ? WHERE id = ?",
                    (code, category_id, edited_status.lower(), selected_id),
                )
                db.commit()
                added_count = 0
                duplicate_count = 0
                for image in additional_images:
                    _, created = register_image(db, code, category_name, image.getvalue())
                    if created:
                        added_count += 1
                    else:
                        duplicate_count += 1
                st.success(
                    f"Design changes saved. Added {added_count} image(s)."
                    + (f" Skipped {duplicate_count} duplicate(s)." if duplicate_count else "")
                )
                st.rerun()
            except Exception as exc:
                db.rollback()
                st.error(f"Could not save changes: {exc}")

        if selected_row["image_path"]:
            st.image(selected_row["image_path"], width=280, caption=selected_row["design_code"])

        image_rows = db.execute(
            "SELECT id, image_path, created_at FROM design_images WHERE design_id = ? ORDER BY created_at DESC, id DESC",
            (selected_id,),
        ).fetchall()
        st.divider()
        st.markdown("#### Manage product images")
        st.caption("Remove individual reference photos when they are outdated or incorrect.")
        if image_rows:
            image_ids_to_remove = st.multiselect(
                "Images to remove",
                [row["id"] for row in image_rows],
                format_func=lambda image_id: next(
                    f"Image {image_id} · {Path(row['image_path']).name}"
                    for row in image_rows
                    if row["id"] == image_id
                ),
                key="remove_design_images",
            )
            if st.button("Remove selected images", type="secondary", key="remove_selected_images"):
                if not image_ids_to_remove:
                    st.warning("Select at least one image to remove.")
                else:
                    placeholders = ",".join("?" for _ in image_ids_to_remove)
                    paths = [
                        row["image_path"] for row in image_rows if row["id"] in image_ids_to_remove
                    ]
                    db.execute(
                        f"DELETE FROM design_images WHERE id IN ({placeholders}) AND design_id = ?",
                        (*image_ids_to_remove, selected_id),
                    )
                    db.commit()
                    for image_path in paths:
                        try:
                            Path(image_path).unlink(missing_ok=True)
                        except OSError:
                            pass
                    st.success(f"Removed {len(image_ids_to_remove)} image(s).")
                    st.rerun()
        else:
            st.info("This design has no reference images.")

        st.divider()
        st.markdown("#### Delete design")
        st.caption("This permanently removes the design, its reference images, and indexed features.")
        confirm_delete = st.checkbox(
            f"I understand that '{selected_row['design_code']}' will be permanently deleted.",
            key="confirm_delete_design",
        )
        if st.button("Delete design permanently", type="secondary", key="delete_design"):
            if not confirm_delete:
                st.warning("Confirm the deletion checkbox before continuing.")
            else:
                image_paths = [
                    row["image_path"]
                    for row in db.execute(
                        "SELECT image_path FROM design_images WHERE design_id = ?", (selected_id,)
                    ).fetchall()
                ]
                db.execute("DELETE FROM designs WHERE id = ?", (selected_id,))
                db.commit()
                for image_path in image_paths:
                    try:
                        Path(image_path).unlink(missing_ok=True)
                    except OSError:
                        pass
                st.success("Design deleted permanently.")
                st.rerun()

with tab_dashboard:
    st.markdown("<div class='eyebrow'>Workspace overview</div>", unsafe_allow_html=True)
    st.subheader("Dashboard")
    st.markdown("<div class='section-note'>A quick view of the reference library available to the search engine.</div>", unsafe_allow_html=True)
    designs = db.execute("SELECT COUNT(*) FROM designs").fetchone()[0]
    images = db.execute("SELECT COUNT(*) FROM design_images").fetchone()[0]
    metric_left, metric_right = st.columns(2, gap="large")
    with metric_left:
        st.metric("Registered designs", designs, help="Design codes currently stored in the library.")
    with metric_right:
        st.metric("Reference images", images, help="Images available for visual matching.")
