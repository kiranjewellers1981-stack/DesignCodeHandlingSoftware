import streamlit as st
from database.connection import connect
from manage_designs import render_manage_designs
from services.search_service import register_image, search

st.set_page_config(page_title="Jewellery Design Finder", layout="wide")
db = connect()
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
    .eyebrow { color: #94733d; font-size: .68rem; font-weight: 700; letter-spacing: .12em; text-transform: uppercase; }
    .section-note { color: #69736a; margin-top: -.4rem; margin-bottom: .9rem; font-size: .9rem; }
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
    </style>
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
        with st.container(border=True):
            st.markdown("#### Design details")
            st.caption("Give your reference a code and category.")
            code = st.text_input("Design code", placeholder="e.g. RING1001")
            category = st.text_input("Category", "Rings")
            register_clicked = st.button("Register image", type="primary", use_container_width=True)
    with register_right:
        with st.container(border=True):
            st.markdown("#### Reference photo")
            st.caption("Choose a clear image that shows the design details.")
            upload = st.file_uploader("Reference image", type=["jpg", "jpeg", "png", "webp", "bmp"], key="register")
            if upload:
                st.image(upload, caption="Reference preview", width=260)
    if register_clicked:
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
    st.subheader("Search your design library")
    st.caption("Upload a product photo, adjust your filters, and compare it with your references.")
    left, middle, right = st.columns([1.05, 0.9, 1.25], gap="medium")
    with left:
        with st.container(border=True):
            st.markdown("#### Search settings")
            st.caption("Choose what to search and add a photo.")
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
        with st.container(border=True):
            st.markdown("#### Your photo")
            st.caption("The image used for comparison")
            if query:
                st.image(query, use_container_width=True)
                st.caption("Query image used for matching")
            else:
                st.info("Upload an image to preview it here.")

    with right:
        with st.container(border=True):
            st.markdown("#### Search results")
            st.caption("Matches from your reference library")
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
    render_manage_designs(db)

with tab_dashboard:
    st.markdown("<div class='eyebrow'>Workspace overview</div>", unsafe_allow_html=True)
    st.subheader("Dashboard")
    st.markdown("<div class='section-note'>A quick view of the reference library available to the search engine.</div>", unsafe_allow_html=True)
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
