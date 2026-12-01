"""Inference with same preprocessing and vectorizer as training."""
import csv
import io
from app.services.preprocessing_service import preprocess_text
from app.services.training_service import CLASSES


class PredictionError(ValueError):
    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


def predict_single(text, model, vectorizer):
    if not text or not text.strip():
        raise PredictionError('Komentar kosong')
    cleaned = preprocess_text(text)
    if not cleaned:
        raise PredictionError('Komentar kosong setelah preprocessing')
    return str(model.predict(vectorizer.transform([cleaned]))[0])


def predict_batch(stream, comment_column, model, vectorizer, filename=''):
    """Predict a CSV or Excel upload against the selected trained model.

    Both formats share one pipeline: extract (text, row_number) pairs for the
    chosen comment column, preprocess + predict each, and reject empty rows.
    Format is decided by the upload's filename (``stream`` may be a bare
    BytesIO without a name attribute).
    """
    filename = (filename or getattr(stream, 'filename', '') or '').lower()
    is_excel = filename.endswith(('.xlsx', '.xls'))
    rows, rejected = [], 0
    counts = {label: 0 for label in CLASSES}

    if is_excel:
        from openpyxl import load_workbook
        workbook = load_workbook(stream, read_only=True, data_only=True)
        worksheet = workbook.active
        rows_iter = worksheet.iter_rows(values_only=True)
        header = next(rows_iter, None)
        if not header:
            raise PredictionError('Excel kosong', field='file')
        names = [str(cell).strip() if cell is not None else '' for cell in header]
        if not comment_column or comment_column not in names:
            raise PredictionError('Pilih kolom komentar yang tersedia', field='comment_column')
        column_index = names.index(comment_column)
        record_number = 1
        for cells in rows_iter:
            record_number += 1
            if column_index >= len(cells):
                rejected += 1
                continue
            raw = cells[column_index]
            text = ('' if raw is None else str(raw)).strip()
            try:
                label = predict_single(text, model, vectorizer)
            except PredictionError:
                rejected += 1
                continue
            rows.append({'row_number': record_number, 'text': text, 'predicted_label': label})
            counts[label] += 1
        return {'rows': rows, 'rejected': rejected, 'counts': counts}

    try:
        decoded = stream.read().decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise PredictionError('CSV harus UTF-8', field='file') from exc
    try:
        sample = decoded[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=',;\t|')
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(io.StringIO(decoded, newline=''), dialect=dialect, strict=True)
        if not reader.fieldnames or not comment_column or comment_column not in reader.fieldnames:
            raise PredictionError('Pilih kolom komentar yang tersedia', field='comment_column')
        for row_number, record in enumerate(reader, start=2):
            text = (record.get(comment_column) or '').strip()
            try:
                label = predict_single(text, model, vectorizer)
            except PredictionError:
                rejected += 1
                continue
            rows.append({'row_number': row_number, 'text': text, 'predicted_label': label})
            counts[label] += 1
    except csv.Error as exc:
        raise PredictionError('Struktur CSV tidak valid', field='file') from exc
    return {'rows': rows, 'rejected': rejected, 'counts': counts}
