# theSAVE. Music (v0.2.0)

Pemutar musik lokal (PySide6) dengan pustaka SQLite, Equalizer 10-band, spektrum real-time, editor tag, dan lirik.

## Menjalankan
```
pip install -r requirements.txt
python thesave_music.py
```
(Opsional, Windows: `pip install -r requirements-optional.txt` untuk kontrol media sistem.)
Data pengguna ada di `~/.thesave_studio/` (`library.db`, cache sampul, `thesave.log`). Cek `thesave.log` pertama kali
bila ada yang tidak berfungsi; baris awal sesi mencatat versi PySide6/Qt, status `QAudioBufferOutput`, numpy, dan Equalizer.

## Membuat installer / portable (Windows)
Jalankan `build_windows.bat`, lalu pilih 1 Portable, 2 Installer, 3 Keduanya, atau 0 Batal. Portable menyimpan data di folder `data` di samping program.

```
build_windows.bat                 # uji -> PyInstaller -> installer
build_windows.bat --skip-tests    # lewati uji
build_windows.bat --clean         # hapus build/dist/release lama dulu
build_windows.bat --reuse-build   # pakai hasil PyInstaller yang sudah ada di dist\ (cepat untuk memperbaiki installer)
```
Hasil installer di folder `release\`:
- `theSAVE-Setup-<versi>.exe`: installer (Inno Setup 6.7+ harus terpasang; bila tidak ada, build dianggap gagal). Membuat shortcut Start Menu dan, secara bawaan,
  shortcut Desktop (bisa dimatikan di wizard); mendukung instal per-pengguna tanpa admin atau semua pengguna; saat uninstall
  ditanya apakah data pengguna ikut dihapus.

Identitas penerbit **Saef Media Publication** tertanam di properti file `.exe` (Company/Copyright), di daftar Apps & Features,
dan di installer. Itu adalah *metadata*, bukan tanda tangan digital: tanpa sertifikat code-signing, Windows SmartScreen tetap
bisa menampilkan "Publisher tidak dikenal". Bila Anda punya sertifikat, isi `SIGN_PFX` dan `SIGN_PASSWORD` sebelum menjalankan
`build_windows.bat`; skrip akan menandatangani `theSAVE.exe` dan installer lewat `signtool`.

Ikon dibuat otomatis dari ikon aplikasi (`assets\theSAVE.ico`). Untuk ikon sendiri, letakkan berkas `.ico` bernama sama di
folder `assets` sebelum build. Versi diambil dari `thesave\__init__.py`. ID installer di `installer\theSAVE.iss` jangan diubah
agar pembaruan menimpa instalasi lama.

## Memilih & menghapus banyak sekaligus
| Aksi | Tombol |
|---|---|
| Pilih semua lagu (atau semua album di halaman Album) | `Ctrl+A` |
| Tambah/batal pilih satu lagu atau album | `Ctrl` + klik |
| Pilih rentang | `Shift` + klik (atau seret mouse pada daftar lagu) |
| Blok seleksi album | Seret mouse di area kosong halaman Album (tahan `Ctrl` untuk menambah ke pilihan) |
| Hapus pilihan | `Delete`, atau klik kanan pada pilihan |
| Batalkan pilihan | `Esc`, atau klik di area kosong mana pun |

Klik biasa tetap memutar lagu / membuka album. Konfirmasi hapus muncul sekali untuk seluruh pilihan, dengan kotak centang
untuk juga menghapus file dari disk. Di kolom pencarian, `Ctrl+A` dan `Delete` bekerja pada teks seperti biasa.

Notifikasi "N lagu tidak ditemukan di disk (drive terlepas?)" hanya muncul untuk lagu yang **foldernya** tidak terjangkau
(mis. drive eksternal dicabut). File yang hilang padahal foldernya ada dianggap sengaja dihapus: tetap disembunyikan, tanpa
notifikasi. Pembersihan permanen barunya: menu pengaturan > hapus entri lagu yang hilang.

## Menu klik kanan album, foto Artis/Genre, ganti sampul
Klik kanan kartu album (Album, Artis, Genre, atau sampul detail): Tambahkan ke Playlist, Putar, Acak, Putar Berikutnya, Putar Nanti,
Buat Stasiun, Info Album, Suka, Hapus dari Pustaka.
Halaman Artis dan Genre: klik kanan baris mana pun di daftar kiri (termasuk "Semua Artis"/"Semua Genre") > *Unggah Foto Profil...*
(atau *Hapus Foto Profil* untuk kembali ke bawaan). Klik kanan artis/genre juga punya Putar, Acak, Putar Berikutnya, Putar Nanti.
Seret file gambar ke kartu album untuk mengganti sampulnya (ada konfirmasi; sampul ditulis ke semua file lagu album).

## Pemindaian folder
Pemindaian otomatis saat aplikasi dibuka **mati secara bawaan**. Lagu baru ditambahkan saat Anda menambah folder atau menekan
*Pindai Ulang* di Pengaturan > Folder; opsi *Pindai folder otomatis saat aplikasi dibuka* ada di halaman yang sama.

Jalur file selalu disimpan dalam bentuk baku (`C:\\Musik\\a.mp3`). Dulu file yang sama bisa tersimpan sebagai `C:/Musik/a.mp3`,
`C:/Musik\\a.mp3`, dan `C:\\Musik\\a.mp3` (dialog folder, seret-lepas, dan penelusuran folder menulis pemisah berbeda), sehingga
muncul sebagai lagu ganda. Migrasi database v2 menggabungkannya sekali (favorit dan playlist ikut dipindahkan; cadangan
`library.db.bak-v1` dibuat lebih dulu). Bila setelah itu masih ada ganda, `thesave.log` mencatat baris "Dugaan lagu ganda".

## Struktur
| Modul | Isi |
|---|---|
| `thesave_music.py` | Titik masuk (`main`) |
| `thesave/main_window.py` | Jendela utama `TheSavePlayer` (logika pemutaran, antrean, sesi) |
| `thesave/visualizers.py` | Visualizer banner album dengan 12 gaya (bar, bar cermin, LED, kurva halus, melingkar, oscilloscope, oscilloscope stereo, VU meter, spectrogram, medan spektrum 3D, bola spektrum 3D, pita gelombang); gaya dipilih di Pengaturan Studio > Visualisasi |
| `thesave/animations.py` | Efek animasi UI: tween hover/tekan, fade halaman, crossfade sampul, drawer geser, fade jendela (satu saklar `Motion.enabled`) |
| `thesave/audio_engine.py` | `EqualizerEngine`, `AppAudioOutput`, `EqAwarePlayer` |
| `thesave/eq_dsp.py` | DSP Equalizer (FIR fase-linear, numpy; tanpa Qt) |
| `thesave/tags.py` | Metadata, lirik, penulisan tag atomik |
| `thesave/library_db.py` | SQLite berversi (`PRAGMA user_version`) + migrasi |
| `thesave/workers.py` | Pemindai pustaka & pembuat thumbnail (thread) |
| `thesave/dialogs.py`, `panels.py`, `widgets.py`, `icons.py`, `theme.py`, `i18n.py` | UI, ikon, desain, teks ID/EN |
| `thesave/release_notes.json` | Seluruh riwayat perubahan (dwibahasa ID/EN), developer, dan hak cipta; ditampilkan di Pengaturan > Info > Catatan Rilis |
| `thesave/release_notes.py` | Pemuat dan penyusun HTML catatan rilis (tanpa Qt) |
| `thesave/config.py`, `media_utils.py`, `fft.py` | Konstanta/log/mode portabel, cache sampul & gambar, spektrum |
| `tools/`, `installer/`, `build_windows.bat` | Pembuat ikon & info versi, skrip Inno Setup, build Windows |

## Menguji
Uji berjalan **tanpa GUI, Qt, maupun mutagen** (memakai stub di `tests/qt_stub.py`), jadi cepat dan aman di CI:
```
pip install -r requirements-dev.txt
pytest                      # atau, tanpa pytest:  python tests/run_tests.py
```
Uji ini memeriksa logika (DSP, antrean pemutaran, shuffle, sesi, DB, penulisan tag, pemindai). Suara nyata dan tampilan
tetap harus dicoba manual di Windows.

## Mengubah skema database
Naikkan `SCHEMA_VERSION` di `thesave/config.py`, tambahkan langkah `_migrate_to_vN` pada `LibraryDatabase._migrate`,
dan tambahkan tes migrasinya di `tests/test_library_db.py`. DB lama otomatis dicadangkan ke `library.db.bak-vN`.

## Batasan yang diketahui
- Equalizer bergantung pada `QAudioBufferOutput` (Qt 6.8+) dan numpy; bila tidak tersedia atau gagal, EQ dimatikan dan audio
  diputar normal. Saat EQ aktif, suara tertunda ~0,25 dtk dari posisi seekbar.
- Fade antar lagu berupa fade-out lalu fade-in (bukan crossfade/gapless).
- Uji installer dan versi portable di komputer lain sebelum dirilis.

## Menu Pengaturan (klik kanan logo theSAVE.)
`Pengaturan` berisi: Pengaturan Studio (tab **Visualisasi**: pilih gaya visualizer dengan pratinjau langsung), Bersihkan Lagu yang Hilang, **Bahasa** (Bahasa Indonesia / English),
**Spektrum Audio** (Aktifkan / Nonaktifkan spektrum besar di banner album; pilihan tersimpan), **Efek Animasi** (Aktifkan / Nonaktifkan seluruh animasi UI; pilihan tersimpan) dan, paling bawah, **Info > Catatan Rilis**.

## Catatan rilis & versi
Versi aplikasi ada di `thesave/__init__.py` (`__version__`). Setiap rilis baru: tambahkan entri di **bagian paling atas** daftar
`releases` pada `thesave/release_notes.json` (riwayat lama jangan dihapus), lalu naikkan `__version__`. Tes memastikan keduanya sinkron.

## Lisensi
theSAVE. Music dirilis di bawah GNU GPL versi 3 (lihat `LICENSE`). Komponen pihak ketiga: lihat `THIRD_PARTY_NOTICES.md`.
