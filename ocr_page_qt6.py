"""EYRES-style OCR page widget (PyQt6). Copy into pages/ocr/page_qt6.py."""
from pathlib import Path
import json, threading, traceback
from PyQt6 import QtCore, QtGui, QtWidgets

class ZoomGraphicsView(QtWidgets.QGraphicsView):
    def __init__(self, parent=None): super().__init__(parent); self.zoom_callback=None
    def wheelEvent(self,e):
        if self.zoom_callback: self.zoom_callback(1.2 if e.angleDelta().y()>0 else .8)
        e.accept()

class ZoomImageDialog(QtWidgets.QDialog):
    def __init__(self, pixmap, parent=None):
        super().__init__(parent); self.setWindowTitle('Image Viewer'); self.resize(1100, 800)
        self.pixmap=pixmap; self.zoom=1.0
        self.view=ZoomGraphicsView(); self.view.zoom_callback=self.scale; self.scene=QtWidgets.QGraphicsScene(self.view)
        self.item=self.scene.addPixmap(pixmap); self.view.setScene(self.scene)
        self.view.setDragMode(QtWidgets.QGraphicsView.DragMode.ScrollHandDrag)
        row=QtWidgets.QHBoxLayout(); self.btn_in=QtWidgets.QPushButton('+'); self.btn_out=QtWidgets.QPushButton('−'); self.btn_fit=QtWidgets.QPushButton('Fit'); self.btn_close=QtWidgets.QPushButton('Close')
        for b in (self.btn_in,self.btn_out,self.btn_fit,self.btn_close): row.addWidget(b)
        layout=QtWidgets.QVBoxLayout(self); layout.addLayout(row); layout.addWidget(self.view)
        self.btn_in.clicked.connect(lambda:self.scale(1.25)); self.btn_out.clicked.connect(lambda:self.scale(.8)); self.btn_fit.clicked.connect(self.fit); self.btn_close.clicked.connect(self.close)
        self.fit()
    def scale(self,f): self.zoom=max(.1,min(8,self.zoom*f)); self.view.resetTransform(); self.view.scale(self.zoom,self.zoom)
    def fit(self): self.view.fitInView(self.item,QtCore.Qt.AspectRatioMode.KeepAspectRatio); self.zoom=1.0
    def wheelEvent(self,e): self.scale(1.2 if e.angleDelta().y()>0 else .8)

class OCRWorker(QtCore.QObject):
    finished=QtCore.pyqtSignal(str,str); failed=QtCore.pyqtSignal(str)
    def __init__(self, image, root, output): super().__init__(); self.image=image; self.root=root; self.output=output
    @QtCore.pyqtSlot()
    def run(self):
        try:
            import sys
            engine=self.root/'ocr_engine'
            if str(engine) not in sys.path: sys.path.insert(0,str(engine))
            from core.generalized import GeneralizedOCRPipeline
            pipe=GeneralizedOCRPipeline(engine)
            out=self.output/(self.image.stem+'_'+__import__('hashlib').sha256(str(self.image.resolve()).encode()).hexdigest()[:8]+'_generalized')
            meta=pipe.run(self.image, [], out, keep_exif=True, save_debug=True, auto_rotate=True, tiled=True)
            self.finished.emit(str(out),f"OCR completed: {meta.get('crops','?')} text crops")
        except Exception: self.failed.emit(traceback.format_exc())

class OCRPageQt6(QtWidgets.QWidget):
    toast_requested=QtCore.pyqtSignal(str,str)
    def __init__(self,parent=None):
        super().__init__(parent); self.root=Path(__file__).resolve().parents[2]; self.image=None; self.output=self.root/'ocr_engine'/'outputs'; self.thread=None; self.worker=None; self.results=[]
        self.setStyleSheet(STYLE); self.build()
    def build(self):
        root=QtWidgets.QVBoxLayout(self); root.setContentsMargins(16,16,16,16); root.setSpacing(12)
        top=QtWidgets.QHBoxLayout(); title=QtWidgets.QLabel('OCR Inspection'); title.setStyleSheet('font-size:20px;font-weight:700;color:#14233b'); sub=QtWidgets.QLabel('Text detection, recognition and verification'); sub.setStyleSheet('color:#64748b')
        col=QtWidgets.QVBoxLayout(); col.addWidget(title); col.addWidget(sub); top.addLayout(col); top.addStretch()
        self.open_btn=self.btn('Open Image'); self.run_btn=self.btn('Run OCR',True); self.export_btn=self.btn('Export CSV'); top.addWidget(self.open_btn); top.addWidget(self.run_btn); top.addWidget(self.export_btn); root.addLayout(top)
        cards=QtWidgets.QHBoxLayout(); self.stat_image=self.card('IMAGE','Not loaded'); self.stat_regions=self.card('TEXT REGIONS','—'); self.stat_review=self.card('REVIEW REQUIRED','—'); self.stat_engine=self.card('ENGINE','Generalized OCR')
        for c in (self.stat_image,self.stat_regions,self.stat_review,self.stat_engine): cards.addWidget(c)
        root.addLayout(cards)
        split=QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        left=QtWidgets.QWidget(); lv=QtWidgets.QVBoxLayout(left); lv.setContentsMargins(0,0,0,0); self.image_panel=QtWidgets.QLabel('Open an image to begin OCR inspection'); self.image_panel.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter); self.image_panel.setMinimumSize(500,360); self.image_panel.setStyleSheet('background:#f8fafc;border:1px solid #cbd8e8;border-radius:10px;color:#64748b'); self.image_panel.setCursor(QtGui.QCursor(QtCore.Qt.CursorShape.PointingHandCursor)); lv.addWidget(self.image_panel,1)
        self.image_panel.mousePressEvent=self.popup_image
        right=QtWidgets.QWidget(); rv=QtWidgets.QVBoxLayout(right); rv.setContentsMargins(0,0,0,0); label=QtWidgets.QLabel('Recognized Text'); label.setStyleSheet('font-weight:700;font-size:15px'); rv.addWidget(label)
        self.table=QtWidgets.QTableWidget(0,4); self.table.setHorizontalHeaderLabels(['ROI','Text','Confidence','Review']); self.table.horizontalHeader().setStretchLastSection(True); self.table.horizontalHeader().setSectionResizeMode(1,QtWidgets.QHeaderView.ResizeMode.Stretch); self.table.setAlternatingRowColors(True); rv.addWidget(self.table,1)
        split.addWidget(left); split.addWidget(right); split.setSizes([650,450]); root.addWidget(split,1)
        self.log=QtWidgets.QPlainTextEdit(); self.log.setReadOnly(True); self.log.setMaximumHeight(100); self.log.setPlaceholderText('OCR processing messages…'); root.addWidget(self.log)
        self.open_btn.clicked.connect(self.open_image); self.run_btn.clicked.connect(self.run_ocr); self.export_btn.clicked.connect(self.export_csv)
    def btn(self,t,primary=False):
        b=QtWidgets.QPushButton(t); b.setStyleSheet('QPushButton{padding:8px 14px;border:1px solid #c8d8f0;border-radius:8px;background:#fff;color:#2459c5} QPushButton:hover{background:#edf4ff}'+('QPushButton{background:#2563eb;color:white;border-color:#2563eb}' if primary else '')); return b
    def card(self,label,value):
        w=QtWidgets.QFrame(); w.setStyleSheet('QFrame{background:white;border:1px solid #d1deee;border-radius:10px} QLabel{border:none}'); l=QtWidgets.QVBoxLayout(w); l.addWidget(QtWidgets.QLabel(label)); v=QtWidgets.QLabel(value); v.setStyleSheet('font-size:18px;font-weight:700;color:#14233b'); l.addWidget(v); w.value_label=v; w.setMinimumHeight(75); return w
    def open_image(self):
        f,_=QtWidgets.QFileDialog.getOpenFileName(self,'Open image','','Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)')
        if f: self.image=Path(f); self.show_pixmap(QtGui.QPixmap(f)); self.stat_image.value_label.setText(self.image.name); self.log.appendPlainText('Loaded: '+f)
    def show_pixmap(self,p):
        if p.isNull(): return
        self.image_panel.setPixmap(p.scaled(self.image_panel.size(),QtCore.Qt.AspectRatioMode.KeepAspectRatio,QtCore.Qt.TransformationMode.SmoothTransformation)); self.image_panel.setText('')
    def resizeEvent(self,e):
        super().resizeEvent(e)
        if self.image and self.image_panel.pixmap(): self.show_pixmap(self.image_panel.pixmap())
    def popup_image(self,e):
        p=self.image_panel.pixmap()
        if p and not p.isNull(): ZoomImageDialog(p,self).exec()
    def run_ocr(self):
        if not self.image: QtWidgets.QMessageBox.information(self,'OCR','Please load an image first.'); return
        self.run_btn.setEnabled(False); self.log.appendPlainText('OCR processing started…')
        self.thread=QtCore.QThread(self); self.worker=OCRWorker(self.image,self.root,self.output); self.worker.moveToThread(self.thread); self.thread.started.connect(self.worker.run); self.worker.finished.connect(self.on_done); self.worker.failed.connect(self.on_error); self.worker.finished.connect(self.thread.quit); self.worker.failed.connect(self.thread.quit); self.thread.start()
    def on_done(self,out,msg):
        self.run_btn.setEnabled(True); self.log.appendPlainText(msg); self.load_results(Path(out)); self.thread.deleteLater()
    def on_error(self,msg): self.run_btn.setEnabled(True); self.log.appendPlainText(msg); QtWidgets.QMessageBox.critical(self,'OCR error',msg); self.thread.deleteLater()
    def load_results(self,out):
        jf=out/'readings.json'; self.results=json.loads(jf.read_text(encoding='utf-8')) if jf.exists() else []; self.results=[x for x in self.results if x.get('display',True) and x.get('text')]
        self.table.setRowCount(len(self.results)); review=0
        for i,x in enumerate(self.results):
            req=x.get('review_required',False); review+=int(req)
            vals=[str(x.get('roi_id',i+1)),x.get('text',''),f"{float(x.get('confidence',0))*100:.1f}%",'Review' if req else 'OK']
            for j,v in enumerate(vals): self.table.setItem(i,j,QtWidgets.QTableWidgetItem(v))
        self.stat_regions.value_label.setText(str(len(self.results))); self.stat_review.value_label.setText(str(review))
        annotated=out/'annotated_full_image.jpg'
        if annotated.exists(): self.show_pixmap(QtGui.QPixmap(str(annotated)))
        else: self.show_pixmap(QtGui.QPixmap(str(self.image)))
    def export_csv(self):
        if not self.results: QtWidgets.QMessageBox.information(self,'Export','No OCR result available.'); return
        f,_=QtWidgets.QFileDialog.getSaveFileName(self,'Export results','','CSV (*.csv)')
        if not f: return
        import csv
        with open(f,'w',newline='',encoding='utf-8-sig') as fp:
            w=csv.writer(fp); w.writerow(['ROI','Text','Confidence','Review required']); [w.writerow([x.get('roi_id',''),x.get('text',''),x.get('confidence',''),x.get('review_required',False)]) for x in self.results]
        self.log.appendPlainText('Exported CSV: '+f)

STYLE='''QWidget{background:#eef3f9;color:#172033;font-family:Segoe UI} QFrame{background:white;border:1px solid #d1deee;border-radius:10px} QTableWidget{background:white;border:1px solid #cbd8e8;alternate-background-color:#f6f9fd;gridline-color:#e2eaf4} QHeaderView::section{background:#f4f7fb;padding:7px;border:0;border-bottom:1px solid #cbd8e8;font-weight:600} QPlainTextEdit{background:white;border:1px solid #cbd8e8;border-radius:8px}'''
