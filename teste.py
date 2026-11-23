from pdf2image import convert_from_path
import pytesseract

POPPLER_PATH = r"C:\Users\klj1ct\AppData\Local\Microsoft\WinGet\Packages\oschwartz10612.Poppler_Microsoft.Winget.Source_8wekyb3d8bbwe\poppler-26.09.0\Library\bin"
pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

paginas = convert_from_path("01_09.pdf", dpi=300, poppler_path=POPPLER_PATH)
for i, img in enumerate(paginas, 1):
    texto = pytesseract.image_to_string(img, lang="por", config="--psm 6")
    print(f"--- Página {i} ---\n{texto}")