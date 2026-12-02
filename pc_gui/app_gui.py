import tkinter as tk
from tkinter import ttk, messagebox
import threading
import time
import requests
import mysql.connector
from mysql.connector import Error

# ============================================================================
# CONFIGURACIÓN DE CONEXIÓN (ESP32 Y MYSQL)
# ============================================================================
ESP32_IP_DEFAULT = "192.168.1.94"

DB_CONFIG = {
    "host": "localhost",
    "port": 3306,
    "user": "root",          # Ajusta si usas otro usuario en MySQL
    "password": "ramonsebas1",          # Coloca tu contraseña de MySQL
    "database": "cuarto_frio_db"
}

INTERVALO_MUESTREO_SEG = 2.0


class CuartoFrioApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Control y Persistencia MySQL — Cuarto Frío ESP32")
        self.root.geometry("860x620")
        self.root.resizable(False, False)

        self.monitoreo_activo = False
        self.parametros_cargados = False

        self._construir_interfaz()

    def _construir_interfaz(self):
        # --- Barra superior: IP ESP32 y Control de Muestreo ---
        frame_conn = ttk.LabelFrame(self.root, text="Conexión ESP32", padding=10)
        frame_conn.pack(fill="x", padx=12, pady=(10, 6))

        ttk.Label(frame_conn, text="IP del ESP32:").pack(side="left")
        self.var_ip = tk.StringVar(value=ESP32_IP_DEFAULT)
        ttk.Entry(frame_conn, textvariable=self.var_ip, width=18).pack(side="left", padx=6)

        self.btn_toggle = ttk.Button(
            frame_conn, text="Iniciar Monitoreo y Registro MySQL", command=self.toggle_monitoreo
        )
        self.btn_toggle.pack(side="left", padx=6)

        self.lbl_estado = ttk.Label(frame_conn, text="Detenido", foreground="#b91c1c")
        self.lbl_estado.pack(side="right", padx=6)

        # --- Panel central dividido: Telemetría y Parámetros ---
        panel_medio = ttk.Frame(self.root)
        panel_medio.pack(fill="x", padx=12, pady=6)

        # Izquierda: Telemetría
        frame_tel = ttk.LabelFrame(panel_medio, text="Telemetría en Tiempo Real", padding=10)
        frame_tel.pack(side="left", fill="both", expand=True, padx=(0, 6))

        self.vars_tel = {
            "fecha_hora": tk.StringVar(value="--"),
            "temperatura": tk.StringVar(value="-- °C"),
            "lectura_ldr": tk.StringVar(value="--"),
            "puerta": tk.StringVar(value="--"),
            "movimiento": tk.StringVar(value="--"),
            "ventilador": tk.StringVar(value="--"),
            "luz": tk.StringVar(value="--"),
        }

        etiquetas = [
            ("Fecha/Hora ESP32:", "fecha_hora"),
            ("Temperatura (DHT11):", "temperatura"),
            ("Nivel Luz (LDR):", "lectura_ldr"),
            ("Estado Puerta:", "puerta"),
            ("Movimiento (PIR):", "movimiento"),
            ("Ventilador (IN1):", "ventilador"),
            ("Luz Interior (IN2):", "luz"),
        ]

        for idx, (texto, clave) in enumerate(etiquetas):
            ttk.Label(frame_tel, text=texto).grid(row=idx, column=0, sticky="w", pady=3)
            ttk.Label(
                frame_tel, textvariable=self.vars_tel[clave], font=("Segoe UI", 10, "bold")
            ).grid(row=idx, column=1, sticky="w", padx=12, pady=3)

        # Derecha: Configuración
        frame_cfg = ttk.LabelFrame(panel_medio, text="Parámetros Configurables (POST /api/config)", padding=10)
        frame_cfg.pack(side="right", fill="both", expand=True, padx=(6, 0))

        ttk.Label(frame_cfg, text="Temperatura objetivo (°C):").grid(row=0, column=0, sticky="w", pady=5)
        self.var_temp_obj = tk.StringVar(value="4.0")
        ttk.Entry(frame_cfg, textvariable=self.var_temp_obj, width=12).grid(row=0, column=1, padx=8, pady=5)

        ttk.Label(frame_cfg, text="Umbral luz puerta (0-4095):").grid(row=1, column=0, sticky="w", pady=5)
        self.var_umbral_ldr = tk.StringVar(value="200")
        ttk.Entry(frame_cfg, textvariable=self.var_umbral_ldr, width=12).grid(row=1, column=1, padx=8, pady=5)

        ttk.Label(frame_cfg, text="Tiempo luz sin mov. (seg):").grid(row=2, column=0, sticky="w", pady=5)
        self.var_tiempo_luz = tk.StringVar(value="15")
        ttk.Entry(frame_cfg, textvariable=self.var_tiempo_luz, width=12).grid(row=2, column=1, padx=8, pady=5)

        ttk.Button(
            frame_cfg, text="Guardar en ESP32 y MySQL", command=self.enviar_configuracion
        ).grid(row=3, column=0, columnspan=2, pady=12, sticky="ew")

        # --- Tabla inferior: Últimos registros guardados en MySQL ---
        frame_hist = ttk.LabelFrame(self.root, text="Últimas 10 Lecturas Guardadas en MySQL", padding=10)
        frame_hist.pack(fill="both", expand=True, padx=12, pady=(6, 12))

        columnas = ("id", "fecha_esp32", "temp", "ldr", "puerta", "pir", "fan", "luz")
        self.tabla = ttk.Treeview(frame_hist, columns=columnas, show="headings", height=9)
        encabezados = [
            ("id", "ID", 50),
            ("fecha_esp32", "Fecha/Hora ESP32", 150),
            ("temp", "Temp (°C)", 85),
            ("ldr", "LDR", 75),
            ("puerta", "Puerta", 95),
            ("pir", "PIR", 80),
            ("fan", "Ventilador", 95),
            ("luz", "Luz", 95),
        ]
        for col, titulo, ancho in encabezados:
            self.tabla.heading(col, text=titulo)
            self.tabla.column(col, width=ancho, anchor="center")

        self.tabla.pack(fill="both", expand=True)

    # ------------------------------------------------------------------------
    # PERSISTENCIA MYSQL
    # ------------------------------------------------------------------------
    def _conectar_db(self):
        return mysql.connector.connect(**DB_CONFIG)

    def registrar_lectura_mysql(self, data: dict):
        conn = None
        try:
            conn = self._conectar_db()
            cursor = conn.cursor()
            sql = """
                INSERT INTO lecturas_sensores (
                    fecha_hora_esp32, temperatura, nivel_luz_ldr,
                    puerta_abierta, movimiento_detectado,
                    estado_ventilador, estado_luz, temp_objetivo_vigente
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """
            sens = data["sensores"]
            act = data["actuadores"]
            params = data["parametros"]

            valores = (
                data["fecha_hora"],
                sens["temperatura"],
                sens["lectura_ldr"],
                1 if sens["puerta_abierta"] else 0,
                1 if sens["movimiento"] else 0,
                1 if act["ventilador"] else 0,
                1 if act["luz"] else 0,
                params["temp_objetivo"],
            )
            cursor.execute(sql, valores)
            conn.commit()
        finally:
            if conn and conn.is_connected():
                conn.close()

    def registrar_config_mysql(self, temp_obj: float, umbral_ldr: int, tiempo_luz: int):
        conn = None
        try:
            conn = self._conectar_db()
            cursor = conn.cursor()
            sql = """
                INSERT INTO historial_configuracion (
                    temp_objetivo, umbral_luz_puerta, tiempo_luz_seg, origen
                ) VALUES (%s, %s, %s, 'GUI_PYTHON')
            """
            cursor.execute(sql, (temp_obj, umbral_ldr, tiempo_luz))
            conn.commit()
        finally:
            if conn and conn.is_connected():
                conn.close()

    def refrescar_tabla_mysql(self):
        conn = None
        try:
            conn = self._conectar_db()
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, fecha_hora_esp32, temperatura, nivel_luz_ldr,
                       puerta_abierta, movimiento_detectado,
                       estado_ventilador, estado_luz
                FROM lecturas_sensores
                ORDER BY id DESC
                LIMIT 10
            """)
            filas = cursor.fetchall()

            for item in self.tabla.get_children():
                self.tabla.delete(item)

            for fila in filas:
                self.tabla.insert("", "end", values=(
                    fila[0],
                    str(fila[1]),
                    f"{fila[2]:.1f}",
                    fila[3],
                    "ABIERTA" if fila[4] else "CERRADA",
                    "SI" if fila[5] else "NO",
                    "ON" if fila[6] else "OFF",
                    "ON" if fila[7] else "OFF",
                ))
        except Error:
            pass
        finally:
            if conn and conn.is_connected():
                conn.close()

    # ------------------------------------------------------------------------
    # COMUNICACIÓN HTTP CON ESP32
    # ------------------------------------------------------------------------
    def toggle_monitoreo(self):
        if not self.monitoreo_activo:
            self.monitoreo_activo = True
            self.btn_toggle.config(text="Detener Monitoreo")
            threading.Thread(target=self._bucle_monitoreo, daemon=True).start()
        else:
            self.monitoreo_activo = False
            self.btn_toggle.config(text="Iniciar Monitoreo y Registro MySQL")
            self.lbl_estado.config(text="Detenido", foreground="#b91c1c")

    def _bucle_monitoreo(self):
        while self.monitoreo_activo:
            ip = self.var_ip.get().strip()
            url = f"http://{ip}/api/estado"
            try:
                resp = requests.get(url, timeout=3)
                resp.raise_for_status()
                data = resp.json()

                db_ok = True
                db_err = ""
                try:
                    self.registrar_lectura_mysql(data)
                except Error as e:
                    db_ok = False
                    db_err = str(e)

                self.root.after(0, self._actualizar_ui_estado, data, db_ok, db_err)
            except Exception as e:
                self.root.after(
                    0,
                    lambda msg=str(e): self.lbl_estado.config(
                        text=f"Error ESP32: {msg[:35]}", foreground="#b91c1c"
                    ),
                )
            time.sleep(INTERVALO_MUESTREO_SEG)

    def _actualizar_ui_estado(self, data: dict, db_ok: bool, db_err: str):
        sens = data["sensores"]
        act = data["actuadores"]
        params = data["parametros"]

        self.vars_tel["fecha_hora"].set(data["fecha_hora"])
        self.vars_tel["temperatura"].set(f"{sens['temperatura']:.1f} °C")
        self.vars_tel["lectura_ldr"].set(str(sens["lectura_ldr"]))
        self.vars_tel["puerta"].set("ABIERTA" if sens["puerta_abierta"] else "CERRADA")
        self.vars_tel["movimiento"].set("DETECTADO" if sens["movimiento"] else "SIN MOVIMIENTO")
        self.vars_tel["ventilador"].set("ENCENDIDO" if act["ventilador"] else "APAGADO")
        self.vars_tel["luz"].set("ENCENDIDA" if act["luz"] else "APAGADA")

        if not self.parametros_cargados:
            self.var_temp_obj.set(str(params["temp_objetivo"]))
            self.var_umbral_ldr.set(str(params["umbral_luz_puerta"]))
            self.var_tiempo_luz.set(str(params["tiempo_luz_seg"]))
            self.parametros_cargados = True

        if db_ok:
            self.lbl_estado.config(text="En línea (ESP32 + MySQL OK)", foreground="#15803d")
            self.refrescar_tabla_mysql()
        else:
            self.lbl_estado.config(
                text=f"ESP32 OK | Error MySQL: {db_err[:28]}", foreground="#b45309"
            )

    def enviar_configuracion(self):
        try:
            temp_obj = float(self.var_temp_obj.get())
            umbral_ldr = int(self.var_umbral_ldr.get())
            tiempo_luz = int(self.var_tiempo_luz.get())
            if not (0 <= umbral_ldr <= 4095) or not (1 <= tiempo_luz <= 3600):
                raise ValueError("Valores fuera de rango")
        except ValueError:
            messagebox.showerror(
                "Datos inválidos",
                "Verifica que umbral esté entre 0 y 4095 y el tiempo entre 1 y 3600 s.",
            )
            return

        ip = self.var_ip.get().strip()
        url = f"http://{ip}/api/config"
        payload = {
            "temp_objetivo": temp_obj,
            "umbral_luz_puerta": umbral_ldr,
            "tiempo_luz_seg": tiempo_luz,
        }

        try:
            resp = requests.post(url, json=payload, timeout=3)
            resp.raise_for_status()
            data = resp.json()
            self.registrar_config_mysql(temp_obj, umbral_ldr, tiempo_luz)
            self._actualizar_ui_estado(data, True, "")
            messagebox.showinfo("Listo", "Configuración aplicada en el ESP32 y guardada en MySQL.")
        except Exception as e:
            messagebox.showerror("Error", f"No se pudo guardar la configuración:\n{e}")


if __name__ == "__main__":
    root = tk.Tk()
    app = CuartoFrioApp(root)
    root.mainloop()