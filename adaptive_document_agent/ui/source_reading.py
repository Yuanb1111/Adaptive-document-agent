"""Session-local source downloads kept separate from analysis results and caches."""
from hashlib import sha256
import logging
import re


def render_source_copy(st, raw, filename, *, select_pages=False):
    from adaptive_document_agent.services.source_reading import export_source_copy
    from adaptive_document_agent.extraction.pdf_parser import PDFValidationError

    if not select_pages and not raw.startswith(b'%PDF-'):
        # Keep the original upload error visible for invalid inputs.
        return
    digest = sha256(raw).hexdigest()
    st.caption("Local source slides contain PDF pages and verbatim excerpts. "
               "They have no model analysis or investment recommendation.")
    text = (st.text_input("Optional PDF page numbers, separated by commas (up to 19)",
                          key='source_pages_'+digest, placeholder="Leave empty for automatic selection")
            if select_pages else '')
    try:
        pages = None if not text.strip() else tuple(int(n.strip()) for n in re.split('[,，]',text))
        if pages and (len(pages)>19 or min(pages)<1):
            raise ValueError
    except ValueError:
        st.error("Enter 1 to 19 positive PDF page numbers separated by commas.")
        return
    key = (digest, filename, pages)
    previous = st.session_state.get('local_source_copy')
    if not previous or previous[0]!=key:
        if st.session_state.get('source_copy_error') == key:
            if not st.button('Retry local source export',key='retry_source_'+digest):
                return
        try:
            with st.spinner('Checking the source pages and rendering the reading copy…'):
                checked = export_source_copy(raw,title=filename,pages=pages)
        except PDFValidationError as exc:
            st.session_state['source_copy_error'] = key
            st.warning(str(exc))
            return
        except Exception as exc:
            logging.getLogger(__name__).warning('Source slides failed (%s)',type(exc).__name__)
            st.session_state['source_copy_error'] = key
            st.warning("Could not verify this reading copy. Check the PDF, page numbers and local renderer.")
            return
        st.session_state.pop('source_copy_error',None)
        previous = (key,checked.payload)
        st.session_state['local_source_copy'] = previous
    st.download_button('Download source slides (.pptx)', data=previous[1],
                       file_name='source_reading.pptx',
                       mime='application/vnd.openxmlformats-officedocument.presentationml.presentation',
                       key='source_download_'+digest, on_click='ignore')
