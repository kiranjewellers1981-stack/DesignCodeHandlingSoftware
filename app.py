import hashlib
from io import BytesIO
from html import escape

import streamlit as st
from PIL import Image
from streamlit_cropper import st_cropper
from core.photo_editor import edit_photo
from core.preprocessing import ALLOWED_FORMATS
from database.connection import CLOUD_SCHEMA, SCHEMA, connect
from manage_designs import render_manage_designs
from services.search_service import (apply_feedback_ranking, backfill_deep_embeddings,
                                     next_design_code, record_search_feedback, register_image, search)


def clear_query_photo():
    for key in ("query_photo", "edited_query", "query_results", "query_upload_error",
                "search_review_state", "search_rejected_by_query"):
        st.session_state.pop(key, None)
    st.session_state["query_upload_generation"] = st.session_state.get("query_upload_generation", 0) + 1


def set_query_photo(filename, data):
    clear_query_photo()
    st.session_state["query_photo"] = (filename, data)
    st.session_state["edited_query"] = data


def select_query_file(upload_key):
    upload = st.session_state.get(upload_key)
    if not upload:
        return
    data = upload.getvalue()
    try:
        with Image.open(BytesIO(data)) as image:
            if image.format not in ALLOWED_FORMATS:
                clear_query_photo()
                st.session_state["query_upload_error"] = "Unsupported image format. Use JPG, PNG, WEBP or BMP."
                return
            image.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        clear_query_photo()
        st.session_state["query_upload_error"] = "Could not open the image. Choose a readable image file."
    else:
        set_query_photo(upload.name, data)


def reset_camera(namespace):
    generation = f"{namespace}_camera_generation"
    st.session_state[generation] = st.session_state.get(generation, 0) + 1
    st.session_state.pop(f"{namespace}_capture_bytes", None)


def camera_capture(namespace, label):
    captured_key = f"{namespace}_capture_bytes"
    if (captured := st.session_state.get(captured_key)) is not None:
        return captured
    generation_key = f"{namespace}_camera_generation"
    generation = st.session_state.setdefault(generation_key, 0)
    capture = st.camera_input(
        label, label_visibility="collapsed", key=f"{namespace}_capture_{generation}",
    )
    if capture is not None:
        st.session_state[captured_key] = capture.getvalue()
        st.rerun(scope="fragment")
    return None


def dismiss_query_camera():
    reset_camera("query")


@st.dialog("Capture Image", width="large", on_dismiss=dismiss_query_camera)
def query_camera_dialog():
    with st.container(key="query_camera_dialog"):
        captured = camera_capture("query", "Product photo")
        if captured is None:
            return
        st.image(captured, use_container_width=True)
        st.success("Image Captured", icon=":material/check_circle:")
        with st.container(key="query_camera_actions"):
            retake, proceed = st.columns(2)
            retake.button("Retake", icon=":material/replay:", use_container_width=True,
                          on_click=dismiss_query_camera, key="query_camera_retake")
            if proceed.button("Use This Image", type="primary", icon=":material/check:",
                              use_container_width=True, key="query_camera_confirm"):
                set_query_photo("camera-capture.jpg", captured)
                dismiss_query_camera()
                st.rerun()


def search_placeholder(message):
    st.markdown(
        f'<div class="search-placeholder"><span aria-hidden="true">image</span>{escape(message)}</div>',
        unsafe_allow_html=True,
    )


def ensemble_search(db, data, category_filter, excluded_codes=()):
    algorithm_results = {
        "SIFT": search(db, data, category_filter, "SIFT", limit=10),
        "CLIP": search(db, data, category_filter, "CLIP", limit=10),
        "DINOv2": search(db, data, category_filter, "DINOv2", limit=10),
    }
    weights = {"SIFT": 0.20, "CLIP": 0.40, "DINOv2": 0.40}
    combined_by_code = {}
    for method, matches in algorithm_results.items():
        for item in matches:
            code = item["design_code"]
            if code in excluded_codes:
                continue
            entry = combined_by_code.setdefault(code, {"matches": {}, "result": dict(item)})
            entry["matches"][method] = item
            entry["result"]["valid_matches"] = max(
                entry["result"].get("valid_matches", 0), item.get("valid_matches", 0)
            )
    ranked = []
    for entry in combined_by_code.values():
        methods = entry["matches"]
        total_weight = sum(weights[name] for name in methods)
        score = sum(weights[name] * match["score"] for name, match in methods.items()) / total_weight
        result = entry["result"]
        result["score"] = round(score, 2)
        result["algorithms"] = ", ".join(methods)
        ranked.append(result)
    ranked.sort(key=lambda item: item["score"], reverse=True)
    if ranked:
        margin = ranked[0]["score"] - ranked[1]["score"] if len(ranked) > 1 else ranked[0]["score"]
        ranked[0]["match_label"] = (
            "Strong match" if ranked[0]["score"] >= 70 and margin >= 10
            else "Potential match" if ranked[0]["score"] >= 45 else "Possible match"
        )
    return apply_feedback_ranking(db, ranked)


def rescan_search(db, data, category_filter, algorithm, excluded_code):
    if algorithm == "DINOv2":
        candidates = search(db, data, category_filter, "DINOv2", limit=10)
        candidates = [item for item in candidates if item["design_code"] != excluded_code]
        return apply_feedback_ranking(db, candidates)
    return ensemble_search(db, data, category_filter, excluded_codes={excluded_code})


@st.dialog("Search Results", width="large")
def search_results_dialog(photo, filename, category, algorithm, threshold, results, error, query_hash):
    with st.container(key="search_results_dialog"):
        with st.container(border=True, key="search_query_summary"):
            preview, details = st.columns([1, 2], vertical_alignment="center")
            preview.image(photo, use_container_width=True)
            details.text(filename)
            details.caption(f"{category} · {algorithm}")
            details.caption(f"Minimum retrieval score: {threshold}%" if threshold else "Any retrieval score")
        if error:
            st.error(error)
        elif not results:
            st.markdown("#### Search result not found" if algorithm == "Consensus" else "#### No matching designs found")
            search_placeholder(
                "DINOv2's top design was not found in CLIP's top three results."
                if algorithm == "Consensus" else "No designs matched your current search settings."
            )
        else:
            review_mode = algorithm in {"Consensus", "DINOv2"}
            if review_mode and st.session_state.get("active_search_results") is not None:
                results = st.session_state["active_search_results"]
            review = st.session_state.setdefault(
                "search_review_state", {"rejected": [], "accepted": None, "query_hash": query_hash}
            )
            if review.get("accepted"):
                st.success(f"Accepted result: {review['accepted']['design_code']}", icon=":material/check_circle:")
                st.caption("This result was confirmed for the current search.")
                return
            available = [result for result in results
                         if result["design_code"] not in review.get("rejected", [])]
            if not available:
                st.markdown("#### No more suitable results")
                search_placeholder("All AI Ensemble candidates were rejected. Try a new search or adjust the image.")
                if st.button("Start over", key="search_review_start_over", use_container_width=True):
                    st.session_state.pop("search_review_state", None)
                    st.rerun()
                return
            result = available[0]
            count = len(results)
            st.caption(f"Reviewing candidate {len(review['rejected']) + 1} of {count}" if review_mode
                       else f"{count} matching {'design' if count == 1 else 'designs'}")
            with st.container(border=True, key="search_match_current"):
                    thumbnail, details = st.columns([1, 2], vertical_alignment="center")
                    try:
                        thumbnail.image(result["image_path"], use_container_width=True)
                    except (OSError, ValueError, st.errors.StreamlitAPIException):
                        thumbnail.caption("Reference image unavailable")
                    with details:
                        candidate_label = '<span>Potential candidate</span>' if result.get("potential_candidate") else ''
                        st.markdown(
                            '<div class="search-match-details">'
                            f'<strong>{escape(result["design_code"])}</strong>'
                            f'{candidate_label}'
                            f'<span>{escape(result.get("match_label", "Match"))}</span>'
                            f'<span>Retrieval score <span class="search-score">{result["score"]:.2f}</span></span>'
                            f'<span>{escape(result["category"])}</span>'
                            f'<small>{escape(result.get("algorithms", ""))}</small>'
                            f'<small>{result["valid_matches"]} valid feature matches</small>'
                            '</div>',
                            unsafe_allow_html=True,
                        )
                    if review_mode:
                        like_col, dislike_col, rescan_col = st.columns(3)
                        if like_col.button(" ", type="primary", icon=":material/thumb_up:",
                                           help="Accept this result", use_container_width=True,
                                           key=f"accept_{result['design_code']}"):
                            record_search_feedback(db, query_hash, result["design_code"], "accepted", algorithm)
                            review["accepted"] = result
                            st.rerun(scope="fragment")
                        if dislike_col.button(" ", icon=":material/thumb_down:",
                                              help="Reject this result and find the next one",
                                              use_container_width=True, key=f"reject_{result['design_code']}"):
                            record_search_feedback(db, query_hash, result["design_code"], "rejected", algorithm)
                            review["rejected"].append(result["design_code"])
                            rejected_by_query = st.session_state.setdefault("search_rejected_by_query", {})
                            rejected_by_query[query_hash] = review["rejected"]
                            st.toast("Searching for the next best result…", icon=":material/search:")
                            st.rerun(scope="fragment")
                        if rescan_col.button(" ", icon=":material/refresh:",
                                             help="Rescan without this result", use_container_width=True,
                                             key=f"rescan_{result['design_code']}"):
                            st.markdown('<div class="rescan-progress"><span>sync</span> Rescanning for the next best result…</div>',
                                        unsafe_allow_html=True)
                            if algorithm == "DINOv2":
                                refreshed = apply_feedback_ranking(
                                    db, [candidate for candidate in search(
                                        db, photo, category, "DINOv2", limit=10
                                    ) if candidate["design_code"] != result["design_code"]]
                                )
                            else:
                                refreshed = ensemble_search(
                                    db, photo, category, excluded_codes={result["design_code"]}
                                )
                            st.session_state["active_search_results"] = refreshed
                            st.session_state["search_review_state"]["rejected"].append(result["design_code"])
                            st.rerun(scope="fragment")


def clear_registration_file():
    for key in ("register_file", "register_photo_id", "register_edited_photo"):
        st.session_state.pop(key, None)


def select_registration_file(upload_key):
    upload = st.session_state.get(upload_key)
    if upload:
        clear_registration_file()
        st.session_state["register_file"] = (upload.name, upload.getvalue())
        st.session_state["register_upload_generation"] += 1


def reset_registration_camera():
    reset_camera("register")
    for key in ("register_capture_confirmed", "register_camera_error"):
        st.session_state.pop(key, None)


def save_registration(category, data, db=None):
    try:
        with st.spinner("Uploading image and indexing design…"):
            if db is None:
                db = get_app_database()
            code = next_design_code(db, category)
            _, created = register_image(db, code.strip(), category.strip(), data)
            if not created:
                # The service may have inserted a design before detecting a duplicate photo.
                db.rollback()
                return "Exact duplicate image skipped."
    except Exception as exc:
        if db is not None:
            db.rollback()
        return str(exc)
    clear_registration_file()
    reset_registration_camera()
    st.session_state["register_success"] = "Reference image registered."
    st.rerun()


@st.dialog("Capture Image", width="large")
def register_camera_dialog(category, code):
    with st.container(key="register_camera_dialog"):
        captured = camera_capture("register", "Reference photo")
        if captured is None:
            return

        confirmed = st.session_state.get("register_capture_confirmed", False)
        if confirmed:
            st.markdown('<span class="register-confirmation" hidden></span>', unsafe_allow_html=True)
        st.image(captured, use_container_width=True)
        if confirmed:
            with st.container(border=True, key="register_camera_details"):
                category_col, code_col = st.columns(2)
                category_col.caption("Category")
                category_col.text(category or "—")
                code_col.caption("Next design code")
                code_col.text(code or "—")
        else:
            st.success("Image Captured", icon=":material/check_circle:")

        with st.container(key="register_camera_actions"):
            retake, proceed = st.columns(2)
            retake.button("Retake", icon=":material/replay:", use_container_width=True,
                          on_click=reset_registration_camera, key="register_camera_retake")
            if confirmed:
                submit = proceed.empty()
                if submit.button("Register Image", type="primary", icon=":material/check:",
                                 disabled=not code, use_container_width=True, key="register_camera_save"):
                    submit.button("Registering…", type="primary", disabled=True, use_container_width=True,
                                  key="register_camera_saving")
                    st.session_state["register_camera_error"] = save_registration(category, captured)
                    st.rerun(scope="fragment")
                if error := st.session_state.get("register_camera_error"):
                    st.error(error)
            elif proceed.button("Use This Image", type="primary", icon=":material/check:",
                                use_container_width=True, key="register_camera_confirm"):
                st.session_state["register_capture_confirmed"] = True
                st.rerun(scope="fragment")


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
def get_database(schema_key):
    # Streamlit hashes this argument, so a schema edit reruns initialization.
    return connect()


def get_app_database():
    # SQLite connections belong to the script thread that created them.
    if str(st.secrets.get("SUPABASE_DB_URL", "")).strip():
        return get_database((SCHEMA, CLOUD_SCHEMA))
    return connect()


db = get_app_database()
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
    [data-testid="stTab"]:first-child[aria-selected="true"] .react-aria-SelectionIndicator {
        background-color: #244a3c;
    }
    .stTabs [data-baseweb="tab-panel"] { padding-top: 1.3rem; }
    [data-testid="stVerticalBlockBorderWrapper"] > div { background: #fff; border-color: #e7e8e1; border-radius: 14px; }
    [data-testid="stMetric"] { background: #fff; border: 1px solid #e7e8e1; border-radius: 14px; padding: 1.2rem; }
    [data-testid="stMetricLabel"] { color: #69736a; }
    .stButton button[kind="primary"], .stFormSubmitButton button[kind="primary"] { background: #244a3c; border-color: #244a3c; color: #fff; }
    .stButton button, .stFormSubmitButton button { border-radius: .55rem; }
    [data-testid="stFileUploaderDropzone"] { border: 1px dashed #b8c8b9; border-radius: 12px; background: #f7faf6; }
    .st-key-register_design_card {
        max-width: 33rem; margin-inline: auto; padding: clamp(1rem, 3vw, 1.5rem);
        background: #fafaf8; border-color: #d5d8d3; border-radius: .75rem;
        box-shadow: 0 .35rem 1rem #20392b0a;
    }
    .st-key-register_design_card h3 { color: #1b493d; font-size: clamp(1.4rem, 4vw, 1.85rem); }
    .st-key-register_design_card h3::after {
        content: ""; display: block; margin-top: .55rem;
        width: 4.5rem; height: .2rem; background: #16803d; border-radius: .2rem;
    }
    .st-key-register_design_card [data-testid="stTextInput"] [data-baseweb="input"] { background: #eceeed; }
    .st-key-register_design_card input:disabled { -webkit-text-fill-color: #202522; opacity: 1; }
    .st-key-register_design_card [data-testid="stTextInput"] label p { color: #49534d; }
    :is(.st-key-register_design_card, .st-key-query_image_card) [data-testid="stFileUploaderDropzoneInstructions"] {
        display: none;
    }
    :is(.st-key-register_design_card, .st-key-query_image_card) [data-testid="stFileUploaderDropzone"] {
        display: flex; padding: 0; border: 0; background: transparent;
    }
    :is(.st-key-register_design_card, .st-key-query_image_card) [data-testid="stFileUploaderDropzone"] :has(> button) {
        width: 100%;
    }
    :is(.st-key-register_design_card, .st-key-query_image_card) [data-testid="stFileUploaderDropzone"] button,
    .st-key-open_register_camera button,
    .st-key-open_query_camera button,
    .st-key-query_camera_retake button,
    .st-key-register_camera_retake button {
        width: 100%; min-height: 44px; border: 1px solid #1b493d;
        background: #f5f8f5; color: #1b493d; font-weight: 600; border-radius: .6rem;
    }
    .st-key-register_file_save button, .st-key-register_camera_actions button { min-height: 44px; }
    .st-key-register_file_save button:disabled,
    .st-key-register_camera_save button:disabled { background: #e8eee9; color: #526357; border-color: #d5d8d3; }
    .st-key-register_file_preview { background: #f2f6f1; }
    .st-key-register_file_preview img { max-height: 8rem; object-fit: contain; border-radius: .5rem; }
    .st-key-register_file_preview :is(p, pre) { overflow-wrap: anywhere; white-space: normal; }
    .st-key-search_workspace { width: 100%; max-width: 40rem; margin-inline: auto; }
    .st-key-search_workspace h3 { color: #1b493d; font-size: clamp(1.45rem, 5vw, 1.95rem); }
    .st-key-search_workspace h3::after {
        content: ""; display: block; width: 4.5rem; height: .2rem; margin-top: .5rem;
        border-radius: 1rem; background: #16803d;
    }
    .st-key-search_workspace h4, .st-key-query_image_card strong { color: #1b493d; }
    :is(.st-key-search_settings_card, .st-key-search_photo_card) {
        background: #fafaf8; border-color: #d5d8d3; border-radius: .75rem;
        box-shadow: 0 .2rem .8rem #20392b0a;
    }
    .st-key-query_image_card { padding: .75rem; border-radius: .65rem; background: #edf4ef; }
    .search-placeholder {
        display: grid; justify-items: center; gap: .2rem; padding: .9rem;
        border: 1px dashed #a6c7b5; border-radius: .65rem; background: #f3f7f4;
        color: #495b53; text-align: center;
    }
    .search-placeholder span { font: normal 2rem "Material Symbols Rounded"; color: #70847a; }
    .st-key-search_photo_row img, .st-key-search_results_dialog img {
        max-height: 8rem; object-fit: contain; border-radius: .5rem;
    }
    :is(.st-key-search_photo_row, .st-key-search_results_dialog) :is(p, pre) {
        white-space: normal; overflow-wrap: anywhere;
    }
    .st-key-search_photo_row .stMarkdown p { margin-bottom: 0; }
    .st-key-submit_design_search button, .st-key-design_search_pending button { min-height: 44px; }
    .st-key-design_search_pending button { opacity: .6; }
    .search-score {
        display: inline-block; padding: .1em .45em; margin-left: .2em;
        border-radius: .45rem; background: #e1eee3; color: #1b493d; font-weight: 650;
    }
    .rescan-progress { color: #1b493d; font-weight: 650; padding: .5rem 0; }
    .rescan-progress span { display: inline-block; animation: rescan-spin .8s linear infinite; font-family: "Material Symbols Rounded"; vertical-align: -2px; }
    @keyframes rescan-spin { to { transform: rotate(360deg); } }
    .st-key-search_match_current [data-testid="stHorizontalBlock"]:has(button) {
        display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .65rem;
    }
    .st-key-search_match_current [data-testid="stHorizontalBlock"]:has(button) [data-testid="stButton"] button {
        width: 100%; min-height: 2.75rem; height: 2.75rem; padding: 0;
    }
    [data-testid="stDialog"]:has(:is(.st-key-register_camera_dialog, .st-key-query_camera_dialog, .st-key-search_results_dialog)) {
        padding-block: 0; align-items: center; background: #14221c99;
    }
    [data-testid="stDialog"] > div:has(:is(.st-key-register_camera_dialog, .st-key-query_camera_dialog, .st-key-search_results_dialog)) {
        width: min(94vw, 42rem); max-width: min(94vw, 42rem);
        max-height: 94dvh; overflow: auto;
    }
    [data-testid="stDialog"] > div:has(:is(.st-key-register_camera_dialog, .st-key-query_camera_dialog)) {
        max-height: 100dvh;
    }
    [role="dialog"]:has(:is(.st-key-register_camera_dialog, .st-key-query_camera_dialog, .st-key-search_results_dialog))
        :is(h2, [aria-label="Close"]) { color: white; }
    [role="dialog"]:has(:is(.st-key-register_camera_dialog, .st-key-query_camera_dialog, .st-key-search_results_dialog)) h2 {
        background: #1b493d; padding: 1rem 3.5rem 1rem 1.5rem; border: 0;
    }
    [role="dialog"]:has(:is(.st-key-register_camera_dialog, .st-key-query_camera_dialog, .st-key-search_results_dialog)) h2::before {
        content: "photo_camera"; font: normal 1.5rem "Material Symbols Rounded";
        display: inline-block; vertical-align: middle; margin-right: .55rem;
    }
    [role="dialog"]:has(.st-key-search_results_dialog) h2::before { content: "search"; }
    [role="dialog"]:has(:is(.st-key-register_camera_dialog, .st-key-query_camera_dialog)) h2 {
        padding-top: .5rem; padding-bottom: .5rem; font-size: .75rem; line-height: 1.1;
    }
    [role="dialog"]:has(:is(.st-key-register_camera_dialog, .st-key-query_camera_dialog)) [aria-label="Close"] {
        top: .35rem; right: .65rem; width: 2rem; height: 2rem;
        display: flex; align-items: center; justify-content: center;
        border-radius: 999px; background: #ffffff22; color: #fff;
    }
    [role="dialog"]:has(:is(.st-key-register_camera_dialog, .st-key-query_camera_dialog)) h2::before {
        font-size: 1rem;
    }
    :is(.st-key-search_results_dialog, .st-key-query_camera_dialog, .st-key-register_camera_dialog) {
        max-height: max(9rem, calc(100dvh - 4rem)); overflow-y: auto; overscroll-behavior: contain;
        padding: .15rem .3rem 0 .15rem;
    }
    :is(.st-key-register_camera_dialog, .st-key-query_camera_dialog)
        [data-testid="stCameraInput"],
    :is(.st-key-register_camera_dialog, .st-key-query_camera_dialog)
        [data-testid="stCameraInputWebcamComponent"] {
        margin-bottom: 0 !important; padding-bottom: 0 !important;
    }
    .st-key-search_query_summary { background: #f5f7f4; }
    .st-key-search_match_0 { border-color: #86a892; background: #edf4ef; }
    .search-match-details { display: grid; gap: .25rem; font-size: .875rem; overflow-wrap: anywhere; }
    .search-match-details strong { font-size: 1rem; color: #202522; }
    .search-match-details small { color: #59665f; }
    [role="dialog"]:has(.register-confirmation) h2::before { content: "image"; }
    [role="dialog"]:has(.register-confirmation) h2 { font-size: 0; }
    [role="dialog"]:has(.register-confirmation) h2::after {
        content: "Use This Image"; font-size: 1.35rem;
    }
    :is(.st-key-register_camera_dialog, .st-key-query_camera_dialog) img {
        width: min(100%, 24rem); aspect-ratio: 3 / 4; max-height: 100dvh;
        object-fit: contain; object-position: center; margin-inline: auto; border-radius: .65rem;
    }
    :is(.st-key-register_camera_dialog, .st-key-query_camera_dialog) [data-testid="stCameraInput"] video {
        width: min(75vw, 24rem) !important; height: min(100dvh, 32rem) !important;
        aspect-ratio: 3 / 4 !important; max-height: none !important;
        object-fit: cover !important; object-position: center; margin-inline: auto;
    }
    .st-key-query_camera_dialog [data-testid="stCameraInputWebcamComponent"] { position: relative; }
    :is(.st-key-query_camera_dialog, .st-key-register_camera_dialog)
        [data-testid="stCameraInputSwitchButton"] {
        display: flex; position: absolute; top: auto; bottom: 1.25rem; right: 12%; z-index: 5;
        width: 2.75rem; height: 2.75rem; align-items: center; justify-content: center;
        color: #fff; background: #1b493d; border: 2px solid #fff;
        border-radius: 999px; box-shadow: 0 2px 8px #0008;
        mix-blend-mode: normal; opacity: 1;
    }
    :is(.st-key-query_camera_dialog, .st-key-register_camera_dialog)
        [data-testid="stCameraInputSwitchButton"] svg { color: #fff; fill: #fff; }
    :is(.st-key-query_camera_dialog, .st-key-register_camera_dialog)
        [data-testid="stCameraInputWebcamComponent"] { position: relative; }
    :is(.st-key-query_camera_dialog, .st-key-register_camera_dialog)
        [data-testid="stCameraInputButton"] {
        position: absolute; left: 50%; bottom: 1rem; z-index: 5;
        transform: translateX(-50%); margin: 0;
    }
    .st-key-query_camera_dialog [data-testid="stCameraInputWebcamStyledBox"]:has(video) { position: relative; }
    .st-key-query_camera_dialog [data-testid="stCameraInputWebcamStyledBox"]:has(video)::after {
        content: ""; position: absolute; inset: 10% 9%; pointer-events: none;
        background:
            linear-gradient(white, white) top left / 1.6rem 3px,
            linear-gradient(white, white) top left / 3px 1.6rem,
            linear-gradient(white, white) top right / 1.6rem 3px,
            linear-gradient(white, white) top right / 3px 1.6rem,
            linear-gradient(white, white) bottom left / 1.6rem 3px,
            linear-gradient(white, white) bottom left / 3px 1.6rem,
            linear-gradient(white, white) bottom right / 1.6rem 3px,
            linear-gradient(white, white) bottom right / 3px 1.6rem;
        background-repeat: no-repeat; filter: drop-shadow(0 1px 2px #0006);
    }
    :is(.st-key-register_camera_dialog, .st-key-query_camera_dialog) [data-testid="stCameraInputButton"] {
        display: flex; width: 4.5rem; min-height: 4.5rem; margin: .65rem auto;
        align-items: center; justify-content: center; border-radius: 50%;
        background: #1b493d; color: white; font-size: 0;
    }
    :is(.st-key-register_camera_dialog, .st-key-query_camera_dialog) [data-testid="stCameraInputButton"]::before {
        content: "photo_camera"; font: normal 1.8rem "Material Symbols Rounded";
    }
    :is(.st-key-register_camera_dialog, .st-key-query_camera_dialog) [data-testid="stCameraInputButton"]:disabled {
        opacity: .55;
    }
    .st-key-register_camera_details { background: #f0f5ef; }
    [data-testid="stCameraInput"] :is(video, img) {
        width: min(75vw, 24rem) !important; height: min(100dvh, 32rem) !important;
        aspect-ratio: 3 / 4 !important; max-height: none !important;
        object-fit: contain !important; object-position: center;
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
      [data-testid="stDialog"] > div:has(:is(.st-key-register_camera_dialog, .st-key-query_camera_dialog)) {
        width: 100vw; max-width: 100vw; height: 100dvh; max-height: 100dvh;
      }
      :is(.st-key-register_camera_dialog, .st-key-query_camera_dialog) {
        max-height: calc(100dvh - 1rem); padding: 0 .15rem 0;
      }
      :is(.st-key-register_camera_dialog, .st-key-query_camera_dialog)
          [data-testid="stCameraInput"] :is(video, img) {
        width: min(88vw, 26rem) !important; height: calc(100dvh - 7rem) !important;
      }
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
      .stApp:has([data-testid="stTab"]:first-child[aria-selected="true"]) [data-testid="stToolbar"]::after {
        content: "Jewellery Design Finder";
      }
    }
    :is(.st-key-register_image_actions, .st-key-register_camera_actions, .st-key-register_camera_details)
        [data-testid="stHorizontalBlock"] {
        display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .65rem;
    }
    .st-key-register_preview_row [data-testid="stHorizontalBlock"] {
        display: grid; grid-template-columns: minmax(0, 1.1fr) minmax(0, 1.45fr) auto; gap: .55rem;
    }
    :is(.st-key-register_design_card, .st-key-register_camera_dialog) [data-testid="stColumn"] {
        min-width: 0; width: 100%;
    }
    :is(.st-key-query_image_card, .st-key-query_camera_actions, .st-key-search_photo_actions, .st-key-search_results_dialog)
        [data-testid="stHorizontalBlock"] {
        display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .65rem;
    }
    .st-key-search_results_dialog [data-testid="stHorizontalBlock"] {
        grid-template-columns: minmax(0, 1fr) minmax(0, 2fr);
    }
    .st-key-search_photo_row [data-testid="stHorizontalBlock"] {
        display: grid; grid-template-columns: minmax(0, 1.1fr) minmax(0, 1.45fr) auto; gap: .6rem;
    }
    :is(.st-key-search_workspace, .st-key-query_camera_dialog, .st-key-search_results_dialog) [data-testid="stColumn"] {
        min-width: 0; width: 100%;
    }
    .st-key-manage_page_layout { max-width: 50rem; margin-inline: auto; }
    .st-key-manage_page_layout h3 { color: #1b493d; font-size: clamp(1.45rem, 5vw, 1.95rem); }
    .st-key-manage_page_layout h3::after {
        content: ""; display: block; width: 4rem; height: .2rem; margin-top: .5rem;
        border-radius: 1rem; background: #16803d;
    }
    [data-testid="stTab"]:nth-child(3)[aria-selected="true"] .react-aria-SelectionIndicator {
        background-color: #244a3c;
    }
    :is(.st-key-manage_filter_card, .st-key-manage_library_card) [data-testid="stExpander"] > details {
        background: #fafaf8; border: 1px solid #d5d8d3; border-radius: .75rem;
        box-shadow: 0 .2rem .8rem #20392b0a;
    }
    :is(.st-key-manage_filter_card, .st-key-manage_library_card) summary {
        background: #edf4ee; color: #1b493d; border-radius: .7rem; min-height: 44px;
    }
    :is(.st-key-manage_filter_card, .st-key-manage_library_card) summary p { font-weight: 700; }
    :is(.st-key-manage_filter_card, .st-key-manage_library_card) summary::after {
        content: "expand_more"; margin-left: auto;
        font: normal 1.25rem "Material Symbols Rounded";
    }
    :is(.st-key-manage_filter_card, .st-key-manage_library_card) details[open] > summary::after {
        content: "expand_less";
    }
    .st-key-manage_filter_fields [data-testid="stHorizontalBlock"] {
        display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .65rem;
    }
    :is(.st-key-manage_filter_actions, .st-key-manage_pager, .st-key-manage_delete_actions)
        [data-testid="stHorizontalBlock"] {
        display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .65rem;
    }
    :is(.st-key-manage_page_layout, .st-key-manage_details_dialog) [data-testid="stColumn"] {
        min-width: 0; width: 100%;
    }
    :is(.st-key-manage_filter_actions, .st-key-manage_pager, .st-key-manage_save_action) button {
        min-height: 44px;
    }
    .st-key-manage_filter_actions button[kind="secondaryFormSubmit"] {
        color: #1b493d; border-color: #1b493d; background: #f5f8f5;
    }
    .st-key-manage_filter_actions button[kind="primaryFormSubmit"] {
        color: white; border-color: #1b493d; background: #1b493d;
    }
    .st-key-manage_table { gap: .45rem; }
    :is([class*="st-key-manage_entry_"], [class*="st-key-manage_thumb_active_"],
        [class*="st-key-manage_thumb_item_"]) { position: relative; gap: 0; }
    :is([class*="st-key-manage_entry_"], [class*="st-key-manage_thumb_active_"],
        [class*="st-key-manage_thumb_item_"]) [data-testid="stElementContainer"] {
        position: static;
    }
    :is([class*="st-key-manage_entry_"], [class*="st-key-manage_thumb_active_"],
        [class*="st-key-manage_thumb_item_"]) [data-testid="stBaseButton-secondary"] {
        position: absolute; inset: 0; width: 100%; height: 100%; opacity: 0; z-index: 2;
    }
    .manage-design-row {
        display: grid; grid-template-columns: minmax(0, 1fr) minmax(4.1rem, auto) auto auto;
        gap: clamp(.3rem, 2vw, 1.1rem); align-items: center; min-height: 3.35rem;
        border: 1px solid #d9deda; border-radius: .65rem;
        background: #fff; padding: .45rem .65rem; line-height: 1.25;
    }
    [class*="st-key-manage_entry_"] { padding-bottom: .75rem; }
    [class*="st-key-manage_entry_"]:is(:hover, :focus-within) .manage-design-row {
        border-color: #629879; background: #f3f8f4;
    }
    .manage-row-identity { display: grid; gap: .2rem; min-width: 0; overflow-wrap: anywhere; }
    .manage-row-identity small { color: #58655e; }
    .manage-status {
        justify-self: center; padding: .2rem .5rem; border-radius: 2rem;
        background: #eceeec; color: #4c5650; font-size: .78rem;
    }
    .manage-status.active { background: #e2f1e0; color: #145738; }
    .manage-image-count { display: inline-flex; align-items: center; gap: .2rem; font-size: .85rem; }
    .manage-symbol { font: normal 1.15rem "Material Symbols Rounded"; }
    [data-testid="stDialog"]:has(.st-key-manage_details_dialog) {
        padding-block: 0; align-items: center; background: #14221c99;
    }
    [data-testid="stDialog"] > div:has(.st-key-manage_details_dialog) {
        width: min(94vw, 42rem); max-width: min(94vw, 42rem); max-height: 94dvh; overflow: hidden;
    }
    [role="dialog"]:has(.st-key-manage_details_dialog) :is(h2, [aria-label="Close"]) { color: white; }
    [role="dialog"]:has(.st-key-manage_details_dialog) h2 {
        background: #1b493d; padding: 1rem 3.5rem 1rem 1.5rem; border: 0;
    }
    [role="dialog"]:has(.st-key-manage_details_dialog) h2::before {
        content: "layers"; font: normal 1.5rem "Material Symbols Rounded";
        display: inline-block; vertical-align: middle; margin-right: .55rem;
    }
    .st-key-manage_details_body {
        max-height: max(5rem, calc(91dvh - 11rem)); overflow-y: auto; overscroll-behavior: contain;
        padding: .15rem .35rem .2rem .15rem;
    }
    :is(.st-key-manage_information, .st-key-manage_references) {
        border-color: #d9deda; border-radius: .7rem; background: #fafaf8;
    }
    .st-key-manage_information h4, .manage-section-heading h4 { color: #1b493d; }
    .st-key-manage_information h4, .manage-section-heading {
        background: #edf4ee; border-radius: .45rem; padding: .5rem .65rem;
    }
    .manage-section-heading { display: flex; align-items: center; justify-content: space-between; gap: .5rem; }
    .manage-section-heading h4 { margin: 0; padding: 0; font-size: clamp(.95rem, 4vw, 1.2rem); }
    .manage-section-heading > span { color: #57635d; text-align: right; font-size: .75rem; }
    .st-key-manage_gallery [data-testid="stHorizontalBlock"] {
        display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: .4rem;
    }
    .st-key-manage_gallery button {
        border-radius: 50%; width: 40px; min-height: 40px; padding: 0;
    }
    :is(.st-key-manage_gallery, .st-key-manage_single_preview) img {
        display: block; max-height: 34dvh; width: 100%; object-fit: contain; border-radius: .5rem;
    }
    :is(.st-key-manage_thumbnails, .st-key-manage_pending_previews) {
        overflow-x: auto; overflow-y: hidden; max-width: 100%; padding: .2rem .15rem;
    }
    :is([class*="st-key-manage_thumb_active_"], [class*="st-key-manage_thumb_item_"]) {
        flex-shrink: 0; padding: .18rem; border: 2px solid transparent; border-radius: .5rem;
    }
    [class*="st-key-manage_thumb_active_"] { border-color: #16803d; }
    [class*="st-key-manage_thumb_item_"]:focus-within { border-color: #629879; }
    :is(.st-key-manage_thumbnails, .st-key-manage_pending_previews) img {
        height: 3.5rem; width: 100%; object-fit: contain; border-radius: .35rem;
    }
    .st-key-manage_pending_previews p { overflow-wrap: anywhere; }
    .st-key-manage_details_dialog [data-testid="stFileUploaderDropzone"] {
        flex-wrap: wrap; padding: .65rem;
    }
    .st-key-manage_save_action {
        padding-block: .15rem; background: #fafaf8;
    }
    @media (max-width: 480px) {
      .st-key-manage_filter_fields [data-testid="stHorizontalBlock"] {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
      .st-key-manage_filter_fields [data-testid="stColumn"]:first-child {
        grid-column: 1 / -1;
      }
    }
    @media (max-width: 480px) {
      .stApp:has([data-testid="stTab"]:nth-child(3)[aria-selected="true"]) [data-testid="stToolbar"]::after {
        content: "Jewellery Design Finder";
      }
    }
    /* Final camera sizing override: keep the enlarged mobile portrait frame. */
    @media (max-width: 600px) {
      [role="dialog"]:has(:is(.st-key-register_camera_dialog, .st-key-query_camera_dialog)) {
        height: 100dvh !important; max-height: 100dvh !important;
      }
      :is(.st-key-register_camera_dialog, .st-key-query_camera_dialog)
          [data-testid="stCameraInput"],
      :is(.st-key-register_camera_dialog, .st-key-query_camera_dialog)
          [data-testid="stCameraInputWebcamComponent"],
      :is(.st-key-register_camera_dialog, .st-key-query_camera_dialog)
          [data-testid="stCameraInputWebcamStyledBox"] {
        width: 100% !important; height: calc(100dvh - 7rem) !important;
        min-height: 0 !important; max-height: none !important;
        display: flex !important; align-items: center; justify-content: center;
      }
      :is(.st-key-register_camera_dialog, .st-key-query_camera_dialog)
          [data-testid="stCameraInput"] :is(video, img) {
        width: 100% !important; height: 100% !important;
        max-width: none !important; max-height: none !important;
        aspect-ratio: 3 / 4 !important;
        object-fit: cover !important;
      }
    }
    </style>
    """,
    unsafe_allow_html=True,
)
tab_search, tab_register, tab_manage, tab_categories, tab_dashboard = st.tabs(
    ["Search Design", "Register Design", "Manage Designs", "Categories", "Dashboard"]
)

with tab_categories:
    st.subheader("Categories")
    with st.form("category_settings"):
        name = st.text_input("Category name", help="Enter an existing category name to update its prefix.").strip()
        new_prefix = st.text_input("Design code prefix", placeholder="e.g. DG_ERG").strip()
        save_category = st.form_submit_button("Save category", type="primary")
    if save_category:
        if not name or not new_prefix:
            st.error("Enter both a category name and a prefix.")
        else:
            try:
                db.execute("INSERT OR IGNORE INTO categories(name) VALUES (?)", (name,))
                category_id = db.execute("SELECT id FROM categories WHERE name=?", (name,)).fetchone()[0]
                db.execute("INSERT INTO category_prefixes(category_id, prefix) VALUES (?, ?) "
                           "ON CONFLICT(category_id) DO UPDATE SET prefix=excluded.prefix", (category_id, new_prefix))
                db.commit()
                st.success("Category and prefix saved.")
            except Exception as exc:
                db.rollback()
                st.error("That prefix is already in use." if "unique" in str(exc).lower()
                         else "Could not save the category. Please try again.")
    category_prefixes = dict((row[0], row[1]) for row in db.execute(
        "SELECT c.name, p.prefix FROM categories c LEFT JOIN category_prefixes p ON p.category_id=c.id ORDER BY c.name"
    ).fetchall())
    if category_prefixes:
        rows_html = "".join(
            f"<tr><td>{escape(name)}</td><td>{escape(prefix or 'Not set')}</td></tr>"
            for name, prefix in category_prefixes.items()
        )
        st.markdown(
            '<table style="width:100%;table-layout:fixed;overflow-wrap:anywhere">'
            '<thead><tr><th scope="col">Category</th><th scope="col">Prefix</th></tr></thead>'
            f"<tbody>{rows_html}</tbody></table>", unsafe_allow_html=True,
        )
    if st.button("Build AI embeddings", help="Add CLIP and DINOv2 embeddings to existing registered images."):
        try:
            with st.spinner("Building CLIP and DINOv2 embeddings..."):
                created_embeddings = backfill_deep_embeddings(db)
            st.success(f"Created {created_embeddings} AI embeddings.")
        except Exception as exc:
            db.rollback()
            st.error(f"Could not build AI embeddings: {exc}")

with tab_register:
    st.session_state.setdefault("register_upload_generation", 0)
    with st.container(border=True, key="register_design_card"):
        st.subheader("Register a Design", anchor=False)
        category = st.selectbox("Category", list(category_prefixes), key="register_category")
        code = ""
        if category_prefixes.get(category):
            try:
                code = next_design_code(db, category)
            except Exception as exc:
                db.rollback()
                st.error(str(exc))
        elif category:
            st.info("Set a design code prefix in the Categories tab.")
        else:
            st.info("Add a category in the Categories tab to register a design.")
        st.text_input("Next design code", value=code, placeholder="Awaiting a configured category", disabled=True)

        pending_file = st.session_state.get("register_file")
        if pending_file:
            filename, source_data = pending_file
            photo_id = hashlib.sha256(source_data).hexdigest()
            if st.session_state.get("register_photo_id") != photo_id:
                st.session_state["register_photo_id"] = photo_id
                st.session_state["register_edited_photo"] = source_data
                st.session_state["register_editor_generation"] = st.session_state.get("register_editor_generation", 0) + 1
            with st.container(border=True, key="register_file_preview"):
                st.markdown("**Uploaded Image**")
                with st.container(key="register_preview_row"):
                    thumbnail, details, remove = st.columns([1.1, 1.45, .5], vertical_alignment="center")
                    try:
                        thumbnail.image(st.session_state["register_edited_photo"], use_container_width=True)
                    except Exception:
                        thumbnail.caption("Preview unavailable")
                    with details:
                        st.markdown(":green[:material/check_circle: Image Uploaded]")
                        st.text(filename)
                    remove.button(":material/delete:", key="register_remove_file",
                                  help="Remove pending image", on_click=clear_registration_file)
                edit_col, reset_col = st.columns(2)
                if edit_col.button("Crop / edit photo", key="register_edit_photo", use_container_width=True):
                    st.session_state["register_editor_generation"] += 1
                    for key in ("register_dialog_rotation", "register_dialog_zoom"):
                        st.session_state.pop(key, None)
                    register_photo_editor_dialog()
                if reset_col.button("Reset photo", key="register_reset_photo", use_container_width=True):
                    st.session_state["register_edited_photo"] = source_data
                    st.rerun()

        with st.container(key="register_image_actions"):
            upload_col, camera_col = st.columns(2)
            upload_key = f"register_file_{st.session_state['register_upload_generation']}"
            upload_col.file_uploader(
                "Upload", type=["jpg", "jpeg", "png", "webp", "bmp"], key=upload_key,
                label_visibility="collapsed", on_change=select_registration_file, args=(upload_key,),
            )
            if camera_col.button("Camera", icon=":material/photo_camera:",
                                 key="open_register_camera", use_container_width=True):
                reset_registration_camera()
                register_camera_dialog(category, code)

        submit = st.empty()
        if submit.button("Register Image", type="primary", disabled=not (code and pending_file),
                         key="register_file_save", use_container_width=True):
            submit.button("Registering...", type="primary", disabled=True, use_container_width=True,
                          key="register_file_saving")
            st.session_state["register_file_error"] = save_registration(
                category, st.session_state["register_edited_photo"], db=db
            )
            st.rerun()
        if error := st.session_state.pop("register_file_error", None):
            st.error(error)
        if success := st.session_state.pop("register_success", None):
            st.success(success)

with tab_search, st.container(key="search_workspace"):
    st.subheader("Search your design library", anchor=False)
    st.caption("Upload a product photo, adjust your filters, and compare it with your references.")
    query_photo = st.session_state.get("query_photo")

    with st.container(border=True, key="search_settings_card"):
        settings_title, consensus_control = st.columns([1, 1], vertical_alignment="center")
        settings_title.markdown("#### Search settings")
        consensus_mode = consensus_control.toggle(
            "AI ensemble search",
            key="search_consensus_mode",
            help="Combine SIFT, CLIP, and DINOv2 with weighted confidence scoring.",
        )
        search_categories = ["All categories"] + [
            row[0] for row in db.execute("SELECT name FROM categories ORDER BY name").fetchall()
        ]
        selected_category = st.selectbox("Category", search_categories, key="search_category")
        category_filter = None if selected_category == "All categories" else selected_category
        algorithm = st.selectbox(
            "Algorithm", ["DINOv2", "CLIP", "SIFT", "ORB", "AKAZE"],
            key="search_algorithm", disabled=consensus_mode,
        )
        # Ensemble review should always be able to inspect the next candidate;
        # do not hide lower-scoring results behind a threshold.
        st.session_state["search_score_threshold"] = 0
        score_threshold = st.selectbox(
            "Minimum retrieval score", [0, 20, 40, 60, 80, 100], index=0,
            format_func=lambda value: f"{value}% and above" if value else "Any score",
            help="Only results at or above this retrieval score will be displayed.",
            key="search_score_threshold", disabled=consensus_mode,
        )
        if not query_photo:
            with st.container(key="query_image_card"):
                st.markdown("**New product image**")
                upload_col, camera_col = st.columns(2)
                upload_key = f"query_file_{st.session_state.get('query_upload_generation', 0)}"
                upload_col.file_uploader(
                    "Upload", type=["jpg", "jpeg", "png", "webp", "bmp"], key=upload_key,
                    on_change=select_query_file, args=(upload_key,), label_visibility="collapsed",
                )
                if camera_col.button("Camera", icon=":material/photo_camera:",
                                     use_container_width=True, key="open_query_camera"):
                    query_camera_dialog()
                if error := st.session_state.get("query_upload_error"):
                    st.error(error)

    if query_photo:
        with st.container(border=True, key="search_photo_card"):
            st.markdown("#### Your photo")
            filename, photo_data = query_photo
            edited_query = st.session_state["edited_query"]
            with st.container(key="search_photo_row"):
                thumbnail, details, remove = st.columns([1.1, 1.45, .5], vertical_alignment="center")
                thumbnail.image(edited_query, use_container_width=True)
                with details:
                    st.markdown(":green[:material/check_circle: Image Uploaded]")
                    st.text(filename)
                remove.button(":material/delete:", help="Remove search image",
                              key="remove_query_photo", on_click=clear_query_photo)
            with st.container(key="search_photo_actions"):
                edit_col, reset_col = st.columns(2)
                if edit_col.button("Edit photo", use_container_width=True):
                    st.session_state["editor_generation"] = st.session_state.get("editor_generation", 0) + 1
                    st.session_state["editor_photo_id"] = hashlib.sha256(photo_data).hexdigest()
                    for key in ("dialog_rotation", "dialog_zoom"):
                        st.session_state.pop(key, None)
                    photo_editor_dialog()
                if reset_col.button("Reset photo", use_container_width=True):
                    st.session_state["edited_query"] = photo_data
                    st.rerun()
        submit = st.empty()
        if submit.button("Search", type="primary", icon=":material/search:",
                         use_container_width=True, key="submit_design_search"):
            submit.button("Searching...", type="primary", disabled=True, use_container_width=True,
                          key="design_search_pending")
            results, error = [], None
            try:
                with st.spinner("Searching the design library..."):
                    if consensus_mode:
                        algorithm_results = {
                            "SIFT": search(db, edited_query, category_filter, "SIFT", limit=10),
                            "CLIP": search(db, edited_query, category_filter, "CLIP", limit=10),
                            "DINOv2": search(db, edited_query, category_filter, "DINOv2", limit=10),
                        }
                        weights = {"SIFT": 0.20, "CLIP": 0.40, "DINOv2": 0.40}
                        combined_by_code = {}
                        for method, matches in algorithm_results.items():
                            for item in matches:
                                code = item["design_code"]
                                entry = combined_by_code.setdefault(code, {"matches": {}, "result": dict(item)})
                                entry["matches"][method] = item
                                entry["result"]["valid_matches"] = max(
                                    entry["result"].get("valid_matches", 0), item.get("valid_matches", 0)
                                )
                        ranked = []
                        for entry in combined_by_code.values():
                            methods = entry["matches"]
                            total_weight = sum(weights[name] for name in methods)
                            score = sum(weights[name] * match["score"] for name, match in methods.items()) / total_weight
                            result = entry["result"]
                            result["score"] = round(score, 2)
                            result["algorithms"] = ", ".join(methods)
                            ranked.append(result)
                        ranked.sort(key=lambda item: item["score"], reverse=True)
                        if ranked:
                            margin = ranked[0]["score"] - ranked[1]["score"] if len(ranked) > 1 else ranked[0]["score"]
                            if ranked[0]["score"] >= 70 and margin >= 10:
                                ranked[0]["match_label"] = "Strong match"
                            elif ranked[0]["score"] >= 45:
                                ranked[0]["match_label"] = "Potential match"
                            else:
                                ranked[0]["match_label"] = "Possible match"
                            # Keep all ranked candidates for accept/reject review.
                            results = apply_feedback_ranking(db, ranked)
                        else:
                            results = []
                    else:
                        results = [
                            result for result in search(db, edited_query, category_filter, algorithm)
                            if result["score"] >= score_threshold
                        ]
            except Exception as exc:
                db.rollback()
                error = str(exc)
            st.session_state["query_results"] = (
                selected_category, "Consensus" if consensus_mode else algorithm,
                score_threshold, results, error, hashlib.sha256(edited_query).hexdigest(),
            )
            rejected_by_query = st.session_state.setdefault("search_rejected_by_query", {})
            query_hash = hashlib.sha256(edited_query).hexdigest()
            st.session_state["search_review_state"] = {
                "rejected": list(rejected_by_query.get(query_hash, [])),
                "accepted": None,
                "query_hash": query_hash,
            }
            st.session_state["active_search_results"] = results
            st.rerun()

    if query_photo and (response := st.session_state.pop("query_results", None)) is not None:
        search_results_dialog(edited_query, filename, *response)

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
