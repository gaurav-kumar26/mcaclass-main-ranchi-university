import streamlit as st
from io import BytesIO
from PIL import Image


MAX_PHOTOS = 10
MAX_TOTAL_BYTES = 32 * 1024 * 1024
MAX_PIXELS = 12_500_000


def _add_photo(upload):
    photos = st.session_state.attendance_images
    if len(photos) >= MAX_PHOTOS or upload.size + sum(map(len, photos)) > MAX_TOTAL_BYTES:
        st.warning("Keep the batch within 10 photos and 32 MiB.")
        return False
    data = upload.getvalue()
    if data in photos:
        return False
    try:
        with Image.open(BytesIO(data), formats=("JPEG", "PNG")) as image:
            if image.width * image.height > MAX_PIXELS:
                st.warning("Choose a photo up to 12.5 megapixels.")
                return False
            image.load()
    except (OSError, ValueError, Image.DecompressionBombError):
        st.warning("Unable to read photo.")
        return False
    photos.append(data)
    return True


@st.dialog("Capture or upload photos")
def add_photos_dialog():

    st.write('Add classroom photos to scan for attendance')

    if 'photo_tab' not in st.session_state:
        st.session_state.photo_tab = 'camera'

    t1, t2 = st.columns(2)

    with t1:
        type_camera = "primary" if st.session_state.photo_tab == 'camera' else 'tertiary'
        if st.button('Camera', type=type_camera, width='stretch'):
            st.session_state.photo_tab = 'camera'



    with t2:
        type_upload = "primary" if st.session_state.photo_tab == 'upload' else 'tertiary'
        if st.button('Upload photos', type=type_upload, width='stretch'):
            st.session_state.photo_tab = 'upload'

    if st.session_state.photo_tab == 'camera':
        cam_photo = st.camera_input('Take Snapshot', key='dialog_cam')
        if cam_photo and _add_photo(cam_photo):
            st.toast('Photo Captured')
            st.rerun()


    if st.session_state.photo_tab == 'upload':
        uploaded_files = st.file_uploader( 'choose image files', type=['jpg', 'png', 'jpeg' ], accept_multiple_files=True, key='dialog_upload')

        if uploaded_files:
            added = False
            skipped = False
            for upload in uploaded_files:
                if _add_photo(upload):
                    added = True
                else:
                    skipped = True
            if added:
                st.toast('Photo Uploaded Successfully')
                if not skipped:
                    st.rerun()

    st.divider()
    if st.button('Done', type='primary', width='stretch'):
        st.rerun()
