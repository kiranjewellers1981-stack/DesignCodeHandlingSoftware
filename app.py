import hashlib
from io import BytesIO

import streamlit as st
from PIL import Image
from streamlit_cropper import st_cropper
from core.photo_editor import edit_photo
from database.connection import connect
from manage_designs import render_manage_designs
from services.search_service import register_image, search


def select_uploaded_file(upload_key):
    if st.session_state.get(upload_key):
        st.session_state.pop("camera_query", None)


def clear_camera_photo():
    st.session_state.pop("camera_query", None)


@st.dialog("Camera", width="large")
def camera_dialog():
    with st.container(key="query_camera_dialog"):
        st.caption("Position the product in the frame, then take the photo.")
        capture = st.camera_input(
            "Product photo",
            label_visibility="collapsed",
            key=f"query_capture_{st.session_state['camera_generation']}",
        )
        if st.button("Take photo", type="primary", disabled=capture is None, use_container_width=True):
            st.session_state["camera_query"] = capture.getvalue()
            st.session_state["query_upload_generation"] = st.session_state.get("query_upload_generation", 0) + 1
            st.rerun()


@st.dialog("Register camera", width="large")
def register_camera_dialog():
    with st.container(key="register_camera_dialog"):
        st.caption("Position the design in the frame, then take the photo.")
        capture = st.camera_input(
            "Reference photo",
            label_visibility="collapsed",
            key=f"register_capture_{st.session_state['register_camera_generation']}",
        )
        if st.button("Take photo", type="primary", disabled=capture is None, use_container_width=True):
            st.session_state["register_camera_photo"] = capture.getvalue()
            st.session_state["register_camera_generation"] += 1
            st.rerun()


@st.dialog("Edit photo", width="large")
def photo_editor_dialog():
    st.caption("Rotate or zoom, then drag the crop box and its corners. Apply when ready.")
    controls, workspace = st.columns([1, 3], gap="medium")
    with controls:
        rotation = st.selectbox("Rotate clockwise", [0, 90, 180, 270],
                                format_func=lambda angle: f"{angle}°", key="dialog_rotation")
        zoom = st.slider("Zoom", 1.0, 3.0, 1.0, 0.1, key="dialog_zoom",
                         help="Zoom crops toward the center before selecting the crop area.")
    with st.spinner("Preparing photo editor…"):
        prepared = edit_photo(st.session_state["edited_query"], rotation, zoom)
    with Image.open(BytesIO(prepared)) as source:
        photo = source.copy()
    with workspace:
        # Keep the initial handles inside the canvas rather than on its clipped edges.
        inset_x = min(max(1, round(photo.width * 0.05)), (photo.width - 1) // 2)
        inset_y = min(max(1, round(photo.height * 0.05)), (photo.height - 1) // 2)
        cropped = st_cropper(photo, realtime_update=True, box_color="#ff4055", stroke_width=4,
                             default_coords=(inset_x, photo.width - inset_x,
                                             inset_y, photo.height - inset_y),
                             key=f"crop_{st.session_state['editor_photo_id']}_{st.session_state['editor_generation']}_{rotation}_{zoom}")
        if st.button("Apply changes", type="primary", use_container_width=True):
            if cropped.width < 1 or cropped.height < 1:
                st.error("Choose a crop with a nonzero width and height.")
            else:
                output = BytesIO()
                cropped.save(output, format="PNG")
                st.session_state["edited_query"] = output.getvalue()
                st.rerun()


@st.dialog("Edit reference photo", width="large")
def register_photo_editor_dialog():
    st.caption("Rotate or zoom, then drag the crop box and its corners. Apply when ready.")
    controls, workspace = st.columns([1, 3], gap="medium")
    with controls:
        rotation = st.selectbox("Rotate clockwise", [0, 90, 180, 270],
                                format_func=lambda angle: f"{angle}°", key="register_dialog_rotation")
        zoom = st.slider("Zoom", 1.0, 3.0, 1.0, 0.1, key="register_dialog_zoom")
    with st.spinner("Preparing photo editor…"):
        prepared = edit_photo(st.session_state["register_edited_photo"], rotation, zoom)
    with Image.open(BytesIO(prepared)) as source:
        photo = source.copy()
    with workspace:
        inset_x = min(max(1, round(photo.width * 0.05)), (photo.width - 1) // 2)
        inset_y = min(max(1, round(photo.height * 0.05)), (photo.height - 1) // 2)
        cropped = st_cropper(photo, realtime_update=True, box_color="#ff4055", stroke_width=4,
                             default_coords=(inset_x, photo.width - inset_x,
                                             inset_y, photo.height - inset_y),
                             key=f"register_crop_{st.session_state['register_editor_generation']}_{rotation}_{zoom}")
        if st.button("Apply crop", type="primary", use_container_width=True):
            output = BytesIO()
            cropped.save(output, format="PNG")
            st.session_state["register_edited_photo"] = output.getvalue()
            st.rerun()


st.set_page_config(page_title="Jewellery Design Finder", layout="wide")


@st.cache_resource(show_spinner=False)
def get_database():
    return connect()


db = get_database()
st.markdown(
    """
    <style>
    .stApp { background: #f7f6f3; color: #252821; }
    [data-testid="stHeader"] { background: #f7f6f3; border-bottom: 1px solid #e5e3dd; }
    [data-testid="stToolbar"] { display: flex; align-items: center; gap: .7rem; padding-left: 2rem; }
    [data-testid="stToolbar"]::before { content: "K"; order: 0; display: grid; place-items: center;
        flex: 0 0 2.2rem; height: 2.2rem; border-radius: .6rem; background: #244a3c;
        color: #fff8e8; font-family: Georgia, serif; font-size: 1.2rem; font-weight: 600; }
    [data-testid="stToolbar"]::after { content: "Jewellery Design Finder"; order: 1;
        color: #212b25; font-size: 1rem; font-weight: 700; letter-spacing: -.02em; white-space: nowrap; }
    [data-testid="stToolbar"] > div { order: 2; flex: 1 1 auto; min-width: 0; }
    .block-container { max-width: 1600px; padding: 4rem 2rem 3rem; }
    .stTabs [data-baseweb="tab-list"] { gap: .4rem; border-bottom: 1px solid #e5e3dd; }
    .stTabs [data-baseweb="tab"] { height: auto; padding: .9rem 1rem; color: #69736a; font-weight: 600; white-space: nowrap; }
    .stTabs [aria-selected="true"] { color: #244a3c !important; }
    .stTabs [data-baseweb="tab-highlight"] { background: #244a3c; }
    .stTabs [data-baseweb="tab-panel"] { padding-top: 1.3rem; }
    [data-testid="stVerticalBlockBorderWrapper"] > div { background: #fff; border-color: #e7e8e1; border-radius: 14px; }
    [data-testid="stMetric"] { background: #fff; border: 1px solid #e7e8e1; border-radius: 14px; padding: 1.2rem; }
    [data-testid="stMetricLabel"] { color: #69736a; }
    .stButton button[kind="primary"], .stFormSubmitButton button[kind="primary"] { background: #244a3c; border-color: #244a3c; color: #fff; }
    .stButton button, .stFormSubmitButton button { border-radius: .55rem; }
    [data-testid="stFileUploaderDropzone"] { border: 1px dashed #b8c8b9; border-radius: 12px; background: #f7faf6; }
    .st-key-query_image_card [data-testid="stFileUploaderDropzone"] { padding: .65rem; }
    [role="dialog"]:has(:is(.st-key-query_camera_dialog, .st-key-register_camera_dialog)) {
        width: calc(100vw - 1rem); max-width: none;
        height: calc(100dvh - 1rem); max-height: none; margin: .5rem; overflow: auto;
    }
    [data-testid="stCameraInput"] :is(video, img) {
        width: 100%; max-height: max(8rem, calc(100dvh - 13rem)); object-fit: contain;
    }
    [data-testid="stImage"] img, [role="dialog"] iframe { max-width: 100%; }
    @media (max-width: 1100px) {
      [data-testid="stHorizontalBlock"] { flex-wrap: wrap; gap: .75rem; }
      [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
        flex: 1 1 18rem; min-width: min(100%, 14rem);
      }
      .block-container { padding-inline: 1rem; }
    }
    @media (max-width: 600px) {
      [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
        flex-basis: 100%; min-width: 0; width: 100%;
      }
      .stButton button, .stFormSubmitButton button { min-height: 44px; }
      [role="dialog"] { max-width: calc(100vw - 1rem); max-height: calc(100dvh - 1rem); overflow: auto; }
    }
    @media (max-width: 768px) {
      .block-container { padding: 4rem 1rem 2.5rem; }
      [data-testid="stToolbar"] { padding-left: 1rem; gap: .5rem; }
      [data-testid="stToolbar"]::after { font-size: .85rem; }
      .stTabs [data-baseweb="tab-list"] { gap: 0; overflow-x: auto; }
      .stTabs [data-baseweb="tab"] { padding: .75rem .7rem; }
    }
    @media (max-width: 480px) {
      [data-testid="stToolbar"]::after { content: "Design Finder"; }
    }
    .st-key-manage_table { max-width: 100%; overflow-x: auto; }
    .st-key-manage_table [data-testid="stHorizontalBlock"] {
        display: grid; grid-template-columns: minmax(6rem, 2fr) minmax(5rem, 1.4fr)
            minmax(4rem, 1fr) minmax(3.5rem, .65fr);
        min-width: 20rem; gap: .5rem; align-items: center;
        padding-block: .3rem; border-bottom: 1px solid #e5e3dd;
    }
    .st-key-manage_table [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
        width: 100%; min-width: 0;
    }
    .st-key-manage_table :is(p, pre) { white-space: normal; overflow-wrap: anywhere; }
    @media (max-width: 900px) {
      .st-key-manage_workspace > [data-testid="stHorizontalBlock"] {
        display: grid; grid-template-columns: minmax(0, 1fr);
      }
      .st-key-manage_workspace [data-testid="stColumn"] { min-width: 0; }
      .st-key-manage_workspace [data-testid="stFileUploaderDropzone"] { flex-wrap: wrap; }
    }
    @media (max-width: 640px) {
      .st-key-manage_headings { display: none; }
      .st-key-manage_table [data-testid="stHorizontalBlock"] {
        min-width: 0; grid-template-columns: repeat(3, minmax(0, 1fr));
        gap: .5rem; padding: .65rem; border: 1px solid #dedfd7;
        border-radius: .7rem; background: white; align-items: start;
      }
      .st-key-manage_table [data-testid="stColumn"]:first-child { grid-column: 1 / -1; }
      .st-key-manage_table [data-testid="stColumn"]::before {
        display: block; font-size: .78rem; color: #59665d;
      }
      .st-key-manage_table [data-testid="stColumn"]:nth-child(2)::before { content: "Category"; }
      .st-key-manage_table [data-testid="stColumn"]:nth-child(3)::before { content: "Status"; }
      .st-key-manage_table [data-testid="stColumn"]:nth-child(4)::before { content: "Images"; }
      .st-key-manage_pager [data-testid="stHorizontalBlock"] {
        display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
      }
      .st-key-manage_pager [data-testid="stColumn"] { min-width: 0; width: 100%; }
    }
    </style>
    """,
    unsafe_allow_html=True,
)
tab_search, tab_register, tab_manage, tab_dashboard = st.tabs(
    ["Search Design", "Register Design", "Manage Designs", "Dashboard"]
)

with tab_register:
    st.session_state.setdefault("register_camera_generation", 0)
    st.subheader("Register a design")
    register_left, register_right = st.columns([0.8, 1.8], gap="large")
    with register_left:
        with st.container(border=True):
            st.markdown("#### Design details")
            code = st.text_input("Design code", placeholder="e.g. RING1001")
            category = st.text_input("Category", "Rings")
            register_clicked = st.button("Register image", type="primary", use_container_width=True)
    with register_right:
        with st.container(border=True, key="register_camera_card"):
            st.markdown("#### Reference photo")
            st.caption("Upload an image or take a clear photo that shows the design details.")
            register_source = st.radio(
                "Photo source",
                ["Upload image", "Use camera"],
                horizontal=True,
                key="register_source",
                label_visibility="collapsed",
            )
            upload = None
            if register_source == "Use camera":
                if st.button("Open camera", key="open_register_camera", use_container_width=True):
                    register_camera_dialog()
                upload = st.session_state.get("register_camera_photo")
            else:
                upload = st.file_uploader(
                    "Reference image",
                    type=["jpg", "jpeg", "png", "webp", "bmp"],
                    key="register",
                )
            if upload:
                source_data = upload.getvalue() if hasattr(upload, "getvalue") else upload
                photo_id = hashlib.sha256(source_data).hexdigest()
                if st.session_state.get("register_photo_id") != photo_id:
                    st.session_state["register_photo_id"] = photo_id
                    st.session_state["register_edited_photo"] = source_data
                    st.session_state["register_editor_generation"] = st.session_state.get("register_editor_generation", 0) + 1
                    for key in ("register_dialog_rotation", "register_dialog_zoom"):
                        st.session_state.pop(key, None)
                st.image(st.session_state["register_edited_photo"], caption="Reference preview", width=360)
                edit_col, reset_col = st.columns(2)
                if edit_col.button("Crop / edit photo", key="register_edit_photo", use_container_width=True):
                    st.session_state["register_editor_generation"] += 1
                    for key in ("register_dialog_rotation", "register_dialog_zoom"):
                        st.session_state.pop(key, None)
                    register_photo_editor_dialog()
                if reset_col.button("Reset photo", key="register_reset_photo", use_container_width=True):
                    st.session_state["register_edited_photo"] = source_data
                    st.rerun()
    if register_clicked:
        if not code or not upload:
            st.error("Design code and image are required.")
        else:
            try:
                with st.spinner("Uploading image and indexing design…"):
                    _, created = register_image(
                        db, code.strip(), category.strip(),
                        st.session_state.get(
                            "register_edited_photo",
                            upload.getvalue() if hasattr(upload, "getvalue") else upload,
                        ),
                    )
                st.success("Reference image registered." if created else "Exact duplicate image skipped.")
            except Exception as exc:
                st.error(str(exc))

with tab_search:
    st.subheader("Search your design library")
    st.caption("Upload a product photo, adjust your filters, and compare it with your references.")
    left, middle, right = st.columns([1.05, 0.9, 1.25], gap="medium")
    with left:
        with st.container(border=True):
            st.markdown("#### Search settings")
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
            with st.container(border=True, key="query_image_card"):
                st.markdown("**New product image**")
                camera_photo = st.session_state.get("camera_query")
                if camera_photo:
                    selected_photo, remove_photo = st.columns([2, 1], gap="small", vertical_alignment="center")
                    selected_photo.write("Camera photo selected")
                    remove_photo.button("Remove", key="remove_camera_photo", on_click=clear_camera_photo)
                upload_key = f"query_file_{st.session_state.get('query_upload_generation', 0)}"
                uploaded_query = st.file_uploader(
                    "Upload a product image", type=["jpg", "jpeg", "png", "webp", "bmp"], key=upload_key,
                    on_change=select_uploaded_file, args=(upload_key,),
                    label_visibility="collapsed",
                )
                if st.button("Open camera", use_container_width=True):
                    st.session_state["camera_generation"] = st.session_state.get("camera_generation", 0) + 1
                    camera_dialog()
            photo_data = uploaded_query.getvalue() if uploaded_query else camera_photo
            search_clicked = st.button("Search", type="primary", use_container_width=True)

    edited_query = None
    with middle:
        with st.container(border=True):
            st.markdown("#### Your photo")
            if photo_data:
                photo_id = hashlib.sha256(photo_data).hexdigest()
                if st.session_state.get("editor_photo_id") != photo_id:
                    st.session_state["editor_photo_id"] = photo_id
                    st.session_state["edited_query"] = photo_data
                    for key in ("dialog_rotation", "dialog_zoom"):
                        st.session_state.pop(key, None)
                edited_query = st.session_state["edited_query"]
                st.image(edited_query, caption="Photo used for matching", use_container_width=True)
                edit_col, reset_col = st.columns(2)
                if edit_col.button("Edit photo", use_container_width=True):
                    st.session_state["editor_generation"] = st.session_state.get("editor_generation", 0) + 1
                    for key in ("dialog_rotation", "dialog_zoom"):
                        st.session_state.pop(key, None)
                    photo_editor_dialog()
                if reset_col.button("Reset photo", use_container_width=True):
                    st.session_state["edited_query"] = photo_data
                    st.rerun()
            else:
                st.info("Upload an image to preview it here.")

    with right:
        with st.container(border=True):
            st.markdown("#### Search results")
            if search_clicked:
                if not photo_data:
                    st.warning("Upload a product image to search.")
                elif edited_query is None:
                    st.warning("Adjust the photo crop before searching.")
                else:
                    try:
                        with st.spinner("Searching the design library…"):
                            results = search(db, edited_query, category_filter, algorithm)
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
    render_manage_designs(db)

with tab_dashboard:
    st.subheader("Dashboard")
    designs = db.execute("SELECT COUNT(*) FROM designs").fetchone()[0]
    images = db.execute("SELECT COUNT(*) FROM design_images").fetchone()[0]
    active_designs = db.execute("SELECT COUNT(*) FROM designs WHERE status = 'active'").fetchone()[0]
    metric_left, metric_middle, metric_right = st.columns(3, gap="medium")
    with metric_left:
        st.metric("Registered designs", designs, help="Design codes currently stored in the library.")
    with metric_middle:
        st.metric("Active designs", active_designs, help="Designs currently included in search.")
    with metric_right:
        st.metric("Reference images", images, help="Images available for visual matching.")
