# Label mesin untuk dataset mentah Freeport — peran anotator mesin.
# Aturan kata-kunci sentimen + penanganan negasi; ambigu -> Netral.
# Label anotator manusia yang sudah ada TIDAK disentuh.
import csv, re
from collections import Counter

POS = {
    'bagus', 'baik', 'mantap', 'keren', 'hebat', 'membantu', 'bermanfaat', 'manfaat',
    'sukses', 'dukung', 'mendukung', 'setuju', 'semoga', 'alhamdulillah', 'terima',
    'makasih', 'apresiasi', 'bangga', 'optimis', 'membaik', 'perbaikan', 'teruskan',
    'lanjutkan', 'semangat', 'terbaik', 'indah', 'aman', 'maju', 'progres',
    'peningkatan', 'oke', 'sip', 'top', 'jos', 'sehat', 'penyelesaian', 'selesaikan',
    'cepat', 'tuntas', 'transparan', 'akurat', 'betul', 'benar', 'persis', 'fakta',
    'solusi', 'bertambah', 'naik', 'berhasil', 'lancar', 'mudah', 'doa', 'jaya',
    'memajukan', 'memberdayakan', 'pemberdayaan', 'kerenbanget', 'bagusbanget',
    'mantapjiwa', 'mantul', 'topmarkotop', 'gemoy', 'lucu', 'asik', 'asyik', 'puas',
    'senang', 'gembira', 'bahagia', 'harapan', 'berharap', 'mendoakan', 'selamat',
    'keberhasilan', 'kebaikan', 'baiknya', 'bagusnya', 'penting', 'berguna',
}
NEG = {
    'buruk', 'rusak', 'merusak', 'kehancuran', 'hancur', 'cianida', 'cyanide',
    'tailing', 'limbah', 'polusi', 'polutan', 'cemar', 'pencemaran', 'korupsi',
    'korup', 'pungli', 'parah', 'jatuh', 'miskin', 'sengsara', 'penderitaan',
    'korban', 'melanggar', 'pelanggaran', 'ingkar', 'bohong', 'dusta', 'manipulasi',
    'sakit', 'mati', 'meninggal', 'tewas', 'banjir', 'longsor', 'kerusakan', 'rugi',
    'merugi', 'penipuan', 'menipu', 'janggal', 'aneh', 'najis', 'kotor', 'bau',
    'berbau', 'hitam', 'gelap', 'kolusi', 'mafia', 'demo', 'demonstrasi', 'protes',
    'tolak', 'menolak', 'penolakan', 'berhenti', 'stop', 'gagal', 'payah', 'jelek',
    'kacau', 'ribut', 'konflik', 'tembak', 'penembakan', 'amuk', 'amarah', 'emosi',
    'takut', 'cemas', 'khawatir', 'waspada', 'waswas', 'ancaman', 'mengancam',
    'bencana', 'tragedi', 'luka', 'mendesak', 'buruk', 'kian', 'memprihatinkan',
    'menyedihkan', 'disayangkan', 'sayangnya', 'petaka', 'nestapa', 'derita',
    'tambangliar', 'ilegal', 'illegal', 'tanpaijin', 'tanpa izin', 'gelap',
    'menghilang', 'hilang', 'lenyap', 'sempit', 'susah', 'sulit', 'berat', 'beban',
    'tangisan', 'menangis', 'aduan', 'keluhan', 'protestasi', 'kritis', 'geger',
    'gempar', 'sensation', 'heboh', 'rusuhi', 'rusuh', 'baku', 'kejar', 'kejaran',
    'buron', 'kabur', 'lolos', 'bolos', 'bosan', 'muak', 'jengkel', 'kesal',
    'kecewa', 'marah', 'geram', 'sebel', 'benci', 'dendam', 'fitnah', 'hoaks',
    'bohongan', 'palsu', 'rekaan', 'karangan',
}
NEGASI = {
    'tidak', 'bukan', 'jangan', 'belum', 'tanpa', 'tak', 'ga', 'gak', 'nggak',
    'enggak', 'kurang', 'bukanlah', 'tanpah', 'tiada', 'nil', 'no', 'janganlah',
    'usah', 'tidaklah', 'bukannya',
}
PENGUAT = {'sangat', 'banget', 'sekali', 'amat', 'parahnya', 'beneran', 'pisan'}


def label_komentar(teks):
    kata = re.findall(r"[^\W\d_]+", teks.lower())
    skor = 0
    negasi = 0  # kedalaman negasi beruntun
    for w in kata:
        if w in NEGASI:
            negasi = 1
            continue
        if w in PENGUAT:
            continue  # penguat mengikuti kata berikutnya tanpa mengubah arah
        p = w in POS
        n = w in NEG
        if p != n:  # hanya salah satu
            arah = 1 if p else -1
            skor += -arah if negasi else arah
        negasi = 0
    if skor > 0:
        return 'Positif'
    if skor < 0:
        return 'Negatif'
    return 'Netral'


def main():
    src = '01_Data_Mentah_Aktivitas_Pertambangan_PT_Freeport_Indonesia (1).csv'
    dst = '01_Data_Mentah_label_mesin.csv'
    with open(src, encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    fields = list(rows[0].keys())

    labeled = 0
    for row in rows:
        label = (row.get('Label') or '').strip()
        if not label:
            label = label_komentar(row.get('Isi Komentar') or '')
            labeled += 1
        row['Label'] = label

    with open(dst, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

    print(f'baris dilabeli mesin : {labeled}')
    print(f'baris total          : {len(rows)}')
    print('sebaran akhir        :', dict(Counter(r['Label'] for r in rows)))
    print(f'tersimpan            : {dst}')


if __name__ == '__main__':
    main()
