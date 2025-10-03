from fastapi import FastAPI, Request, Depends, Form, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from sqlmodel import Session, select
from .db import init_db, get_session
from .models import User, Driver, Job, CalendarEvent
from .security import verify_password
from .seed import seed_initial_users
import os
from datetime import datetime, timedelta
import shutil
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from openpyxl import Workbook
from datetime import datetime

SECRET_KEY = os.getenv("SECRET_KEY", "CHANGE_ME_LONG_RANDOM")
app = FastAPI(title="Taxi Job Tracker — Secure")
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY)

os.makedirs("app/static", exist_ok=True)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")

@app.on_event("startup")
def on_startup():
    init_db()
    with next(get_session()) as s:
        seed_initial_users(s)

def current_user(request: Request) -> str | None:
    return request.session.get("user")

def require_login(request: Request):
    return bool(current_user(request))

def auto_complete_overdue(session: Session):
    now = datetime.utcnow()
    jobs = session.exec(
        select(Job).where(
            Job.end_time != None,
            Job.end_time < now,
            Job.status != "Cancelled",
            Job.status != "Completed",
        )
    ).all()
    changed = 0
    for j in jobs:
        j.status = "Completed"
        session.add(j); changed += 1
    if changed: session.commit()

@app.get("/login", response_class=HTMLResponse)
def login_get(request: Request):
    if current_user(request): return RedirectResponse(url="/")
    return templates.TemplateResponse("login.html", {"request": request, "error": ""})

@app.post("/login")
def login_post(request: Request, email: str = Form(...), password: str = Form(...), session: Session = Depends(get_session)):
    user = session.exec(select(User).where(User.email == email)).first()
    if not user or not verify_password(password, user.password_hash):
        return templates.TemplateResponse("login.html", {"request": request, "error": "Invalid credentials"})
    request.session["user"] = user.email
    request.session["role"] = user.role
    return RedirectResponse(url="/", status_code=303)

@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/login")

@app.get("/", response_class=HTMLResponse)
def home(
    request: Request,
    session: Session = Depends(get_session),
    status: str | None = None,
    q: str | None = None,
    driver_id: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
):
    if not require_login(request): return RedirectResponse(url="/login")
    auto_complete_overdue(session)
    stmt = select(Job)
    if status: stmt = stmt.where(Job.status == status)
    if q:
        like = f"%{q}%"
        stmt = stmt.where((Job.pickup_address.ilike(like)) | (Job.dropoff_address.ilike(like)) | (Job.customer_name.ilike(like)))
    if driver_id and driver_id.isdigit():
        stmt = stmt.where(Job.driver_id == int(driver_id))
    if date_from:
        try: stmt = stmt.where(Job.date_booked >= datetime.fromisoformat(date_from))
        except: ...
    if date_to:
        try: stmt = stmt.where(Job.date_booked <= datetime.fromisoformat(date_to))
        except: ...
    stmt = stmt.order_by(Job.date_booked.desc())
    jobs = session.exec(stmt).all()
    drivers = session.exec(select(Driver).order_by(Driver.name)).all()
    return templates.TemplateResponse("jobs_list.html", {
        "totals": compute_totals(session),
        "request": request, "jobs": jobs, "status": status or "", "q": q or "",
        "drivers": drivers, "driver_id": driver_id or "", "date_from": date_from or "", "date_to": date_to or ""
    })

@app.get("/jobs/new", response_class=HTMLResponse)
def new_job(request: Request, session: Session = Depends(get_session)):
    if not require_login(request): return RedirectResponse(url="/login")
    drivers = session.exec(select(Driver).order_by(Driver.name)).all()
    return templates.TemplateResponse("job_form.html", {"request": request, "job": None, "drivers": drivers})

@app.post("/jobs/create")
def create_job(
    customer_name: str = Form(None), customer_phone: str = Form(None),
    pickup_address: str = Form(...), dropoff_address: str = Form(...),
    pickup_postcode: str | None = Form(None), dropoff_postcode: str | None = Form(None),
    driver_id: int | None = Form(None), status: str = Form("Assigned"),
    pickup_time: str | None = Form(None), end_time: str | None = Form(None),
    price_gbp: float | None = Form(0.0), payment_method: str | None = Form(None),
    notes: str | None = Form(None), session: Session = Depends(get_session),
):
    from datetime import datetime
    dt = datetime.fromisoformat(pickup_time) if pickup_time else None
    et = datetime.fromisoformat(end_time) if end_time else None
    d_name = None; v_reg = None
    if driver_id:
        d = session.get(Driver, driver_id)
        if d: d_name, v_reg = d.name, d.vehicle_reg
    job = Job(pickup_address=pickup_address, dropoff_address=dropoff_address, status=status,
              pickup_postcode=pickup_postcode, dropoff_postcode=dropoff_postcode,
              pickup_time=dt, end_time=et, customer_name=customer_name, customer_phone=customer_phone,
              driver_id=driver_id, driver_name=d_name, vehicle_reg=v_reg,
              price_gbp=price_gbp or 0.0, payment_method=payment_method, notes=notes)
    session.add(job); session.commit()
    return RedirectResponse(url="/", status_code=303)

@app.get("/jobs/{job_id}/edit", response_class=HTMLResponse)
def edit_job(job_id: int, request: Request, session: Session = Depends(get_session)):
    if not require_login(request): return RedirectResponse(url="/login")
    job = session.get(Job, job_id)
    if not job: raise HTTPException(status_code=404, detail="Job not found")
    drivers = session.exec(select(Driver).order_by(Driver.name)).all()
    return templates.TemplateResponse("job_form.html", {"request": request, "job": job, "drivers": drivers})

@app.post("/jobs/{job_id}/update")
def update_job(
    job_id: int,
    customer_name: str = Form(None), customer_phone: str = Form(None),
    pickup_address: str = Form(...), dropoff_address: str = Form(...),
    pickup_postcode: str | None = Form(None), dropoff_postcode: str | None = Form(None),
    driver_id: int | None = Form(None), status: str = Form("Assigned"),
    pickup_time: str | None = Form(None), end_time: str | None = Form(None),
    price_gbp: float | None = Form(0.0), payment_method: str | None = Form(None),
    notes: str | None = Form(None), session: Session = Depends(get_session),
):
    from datetime import datetime
    job = session.get(Job, job_id)
    if not job: raise HTTPException(status_code=404, detail="Job not found")
    job.customer_name = customer_name; job.customer_phone = customer_phone
    job.pickup_address = pickup_address; job.dropoff_address = dropoff_address
    job.pickup_postcode = pickup_postcode; job.dropoff_postcode = dropoff_postcode
    job.status = status
    job.pickup_time = datetime.fromisoformat(pickup_time) if pickup_time else None
    job.end_time = datetime.fromisoformat(end_time) if end_time else None
    job.driver_id = driver_id
    if driver_id:
        d = session.get(Driver, driver_id)
        if d: job.driver_name, job.vehicle_reg = d.name, d.vehicle_reg
    else:
        job.driver_name, job.vehicle_reg = None, None
    job.price_gbp = price_gbp or 0.0; job.payment_method = payment_method; job.notes = notes
    session.add(job); session.commit()
    return RedirectResponse(url="/", status_code=303)

@app.post("/jobs/{job_id}/delete")
def delete_job(job_id: int, request: Request, session: Session = Depends(get_session)):
    if not require_login(request): return RedirectResponse(url="/login")
    job = session.get(Job, job_id)
    if job: session.delete(job); session.commit()
    return RedirectResponse(url="/", status_code=303)

@app.get("/drivers", response_class=HTMLResponse)
def drivers_list(request: Request, session: Session = Depends(get_session)):
    if not require_login(request): return RedirectResponse(url="/login")
    drivers = session.exec(select(Driver).order_by(Driver.name)).all()
    return templates.TemplateResponse("drivers_list.html", {"request": request, "drivers": drivers})

@app.get("/drivers/new", response_class=HTMLResponse)
def drivers_new(request: Request):
    if not require_login(request): return RedirectResponse(url="/login")
    return templates.TemplateResponse("driver_form.html", {"request": request, "driver": None})

@app.post("/drivers/create")
def drivers_create(name: str = Form(...), phone: str = Form(None), vehicle_reg: str = Form(None), notes: str = Form(None), session: Session = Depends(get_session)):
    d = Driver(name=name, phone=phone, vehicle_reg=vehicle_reg, notes=notes)
    session.add(d); session.commit()
    return RedirectResponse(url="/drivers", status_code=303)

@app.get("/drivers/{driver_id}/edit", response_class=HTMLResponse)
def drivers_edit(driver_id: int, request: Request, session: Session = Depends(get_session)):
    if not require_login(request): return RedirectResponse(url="/login")
    d = session.get(Driver, driver_id)
    if not d: raise HTTPException(status_code=404, detail="Driver not found")
    return templates.TemplateResponse("driver_form.html", {"request": request, "driver": d})

@app.post("/drivers/{driver_id}/update")
def drivers_update(driver_id: int, name: str = Form(...), phone: str = Form(None), vehicle_reg: str = Form(None), notes: str = Form(None), session: Session = Depends(get_session)):
    d = session.get(Driver, driver_id)
    if not d: raise HTTPException(status_code=404, detail="Driver not found")
    d.name, d.phone, d.vehicle_reg, d.notes = name, phone, vehicle_reg, notes
    session.add(d); session.commit()
    return RedirectResponse(url="/drivers", status_code=303)

@app.post("/drivers/{driver_id}/delete")
def drivers_delete(driver_id: int, session: Session = Depends(get_session), request: Request = None):
    if request and not require_login(request): return RedirectResponse(url="/login")
    d = session.get(Driver, driver_id)
    if d: session.delete(d); session.commit()
    return RedirectResponse(url="/drivers", status_code=303)

@app.get("/export.csv")
def export_csv(request: Request, session: Session = Depends(get_session),
               status: str | None = Query(default=None),
               date_from: str | None = Query(default=None),
               date_to: str | None = Query(default=None)):
    if not require_login(request): return RedirectResponse(url="/login")
    auto_complete_overdue(session)
    stmt = select(Job)
    if status: stmt = stmt.where(Job.status == status)
    if date_from:
        try: stmt = stmt.where(Job.date_booked >= datetime.fromisoformat(date_from))
        except: ...
    if date_to:
        try: stmt = stmt.where(Job.date_booked <= datetime.fromisoformat(date_to))
        except: ...
    stmt = stmt.order_by(Job.date_booked.desc())
    jobs = session.exec(stmt).all()

    import csv, io
    output = io.StringIO(); w = csv.writer(output)
    w.writerow(["JobID","DateBooked","Status","PickupAddress","PickupPostcode","PickupTime","EndTime","DropoffAddress","DropoffPostcode","CustomerName","CustomerPhone","DriverName","VehicleReg","PriceGBP","PaymentMethod","Notes"])
    for j in jobs:
        w.writerow([j.id, j.date_booked, j.status, j.pickup_address, j.pickup_postcode, j.pickup_time, j.end_time, j.dropoff_address, j.dropoff_postcode, j.customer_name, j.customer_phone, j.driver_name, j.vehicle_reg, j.price_gbp, j.payment_method, j.notes])
    output.seek(0)
    headers = {"Content-Disposition": "attachment; filename=jobs_export.csv"}
    return StreamingResponse(iter([output.getvalue().encode("utf-8")]), media_type="text/csv", headers=headers)

@app.get("/events.json")
def events_json(request: Request, session: Session = Depends(get_session)):
    if not require_login(request): return RedirectResponse(url="/login")
    auto_complete_overdue(session)
    jobs = session.exec(select(Job)).all()
    customs = session.exec(select(CalendarEvent)).all()
    events = []
    for j in jobs:
        start = j.pickup_time or j.date_booked
        end = j.end_time or j.pickup_time or j.date_booked
        color = "#22c55e" if j.status=="Completed" else ("#ef4444" if j.status=="Cancelled" else "#2563eb")
        events.append({"id": f"job-{j.id}", "title": f"{j.driver_name or ''} {j.pickup_address} → {j.dropoff_address}".strip(), "start": start.isoformat() if start else None, "end": end.isoformat() if end else None, "url": f"/jobs/{j.id}/edit", "backgroundColor": color, "borderColor": color})
    for e in customs:
        events.append({"id": f"custom-{e.id}", "title": e.title, "start": e.start_time.isoformat(), "end": e.end_time.isoformat() if e.end_time else None, "url": f"/calendar/events/{e.id}/edit", "backgroundColor": "#0ea5e9", "borderColor": "#0ea5e9"})
    return JSONResponse(events)

@app.get("/calendar", response_class=HTMLResponse)
def calendar_view(request: Request):
    if not require_login(request): return RedirectResponse(url="/login")
    return templates.TemplateResponse("calendar.html", {"request": request})

@app.get("/calendar/events/new", response_class=HTMLResponse)
def cal_new(request: Request):
    if not require_login(request): return RedirectResponse(url="/login")
    return templates.TemplateResponse("calendar_event_form.html", {"request": request, "ev": None})

@app.post("/calendar/events/create")
def cal_create(title: str = Form(...), start_time: str = Form(...), end_time: str = Form(None), notes: str = Form(None), session: Session = Depends(get_session)):
    st = datetime.fromisoformat(start_time)
    et = datetime.fromisoformat(end_time) if end_time else None
    ev = CalendarEvent(title=title, start_time=st, end_time=et, notes=notes)
    session.add(ev); session.commit()
    return RedirectResponse(url="/calendar", status_code=303)

@app.get("/calendar/events/{ev_id}/edit", response_class=HTMLResponse)
def cal_edit(ev_id: int, request: Request, session: Session = Depends(get_session)):
    if not require_login(request): return RedirectResponse(url="/login")
    ev = session.get(CalendarEvent, ev_id)
    if not ev: raise HTTPException(status_code=404, detail="Event not found")
    return templates.TemplateResponse("calendar_event_form.html", {"request": request, "ev": ev})

@app.post("/calendar/events/{ev_id}/update")
def cal_update(ev_id: int, title: str = Form(...), start_time: str = Form(...), end_time: str = Form(None), notes: str = Form(None), session: Session = Depends(get_session)):
    ev = session.get(CalendarEvent, ev_id)
    if not ev: raise HTTPException(status_code=404, detail="Event not found")
    ev.title = title
    ev.start_time = datetime.fromisoformat(start_time)
    ev.end_time = datetime.fromisoformat(end_time) if end_time else None
    ev.notes = notes
    session.add(ev); session.commit()
    return RedirectResponse(url="/calendar", status_code=303)

@app.post("/calendar/events/{ev_id}/delete")
def cal_delete(ev_id: int, session: Session = Depends(get_session)):
    ev = session.get(CalendarEvent, ev_id)
    if ev: session.delete(ev); session.commit()
    return RedirectResponse(url="/calendar", status_code=303)


def compute_totals(session):
    from datetime import datetime, timedelta
    today = datetime.now().date()
    start_week = today - timedelta(days=today.weekday())
    start_month = today.replace(day=1)
    jobs = session.exec(select(Job)).all()
    def total_income_between(fr, to):
        s = 0.0
        for j in jobs:
            if j.pickup_time and fr <= j.pickup_time.date() <= to and j.price:
                s += float(j.price)
        return s
    today_jobs = sum(1 for j in jobs if j.pickup_time and j.pickup_time.date()==today)
    return {
        "today_jobs": today_jobs,
        "today_income": total_income_between(today, today),
        "week_income": total_income_between(start_week, today),
        "month_income": total_income_between(start_month, today),
    }


@app.get("/customers/history", response_class=HTMLResponse)
def customer_history(request: Request, name: str, session: Session = Depends(get_session)):
    q = select(Job).where(Job.customer_name == name).order_by(Job.pickup_time.desc())
    jobs = session.exec(q).all()
    return templates.TemplateResponse("customer_history.html", {"request": request, "name": name, "jobs": jobs})


@app.get("/jobs/{job_id}/print", response_class=HTMLResponse)
def job_print(request: Request, job_id: int, session: Session = Depends(get_session)):
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404)
    return templates.TemplateResponse("job_print.html", {"request": request, "job": job})

@app.get("/jobs/{job_id}/pdf")
def job_pdf(job_id: int, session: Session = Depends(get_session)):
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404)
    from io import BytesIO
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    y = height - 50
    c.setFont("Helvetica-Bold", 16)
    c.drawString(40, y, f"Job Sheet #{job.id}")
    y -= 30; c.setFont("Helvetica", 12)
    def line(lbl, val):
        nonlocal y
        c.drawString(40, y, f"{lbl}: {val or ''}"); y -= 20
    line("Customer", job.customer_name)
    line("Phone", job.customer_phone)
    line("Pickup", f"{job.pickup_address} {job.pickup_postcode}")
    line("Dropoff", f"{job.dropoff_address} {job.dropoff_postcode}")
    line("Pickup Time", str(job.pickup_time))
    line("End Time", str(job.end_time))
    line("Driver", f"{job.driver_name} ({job.vehicle_reg})")
    line("Payment", job.payment_method)
    line("Price", f"£{job.price or 0}")
    y -= 10; c.setFont("Helvetica-Bold", 12); c.drawString(40, y, "Notes:"); y -= 16
    c.setFont("Helvetica", 11)
    for chunk in (job.notes or "").splitlines():
        c.drawString(40, y, chunk[:100]); y -= 14
        if y < 60: c.showPage(); y = height-50
    c.showPage(); c.save()
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="job_{job.id}.pdf"'})


@app.get("/export/xlsx")
def export_xlsx(session: Session = Depends(get_session)):
    wb = Workbook(); ws = wb.active; ws.title = "Jobs"
    ws.append(["Date","Customer","Phone","Pickup","Dropoff","Driver","Vehicle","Price","Status","Notes"])
    for j in session.exec(select(Job).order_by(Job.pickup_time.desc())).all():
        ws.append([str(j.pickup_time or ""), j.customer_name, j.customer_phone, j.pickup_address, j.dropoff_address, j.driver_name, j.vehicle_reg, j.price, j.status, j.notes])
    from io import BytesIO
    buf = BytesIO(); wb.save(buf); buf.seek(0)
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition":"attachment; filename=jobs.xlsx"})


@app.get("/backups", response_class=HTMLResponse)
def backups_page(request: Request):
    os.makedirs("backups", exist_ok=True)
    files = sorted(os.listdir("backups"))
    return templates.TemplateResponse("backups.html", {"request": request, "files": files})

@app.get("/backup/run")
def backup_run():
    os.makedirs("backups", exist_ok=True)
    db = os.getenv("DATABASE_URL", "sqlite:///taxi.db")
    if not db.startswith("sqlite"):
        raise HTTPException(status_code=400, detail="Backups UI only supports SQLite mode.")
    # path after sqlite:///
    path = db.split("sqlite:///")[-1]
    if not os.path.exists(path):
        open(path,"a").close()
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = os.path.join("backups", f"taxi_{ts}.db")
    shutil.copy2(path, dest)
    return RedirectResponse(url="/backups", status_code=302)

@app.get("/backup/restore")
def backup_restore(file: str):
    db = os.getenv("DATABASE_URL", "sqlite:///taxi.db")
    if not db.startswith("sqlite"):
        raise HTTPException(status_code=400, detail="Backups UI only supports SQLite mode.")
    src = os.path.join("backups", file)
    if not os.path.exists(src):
        raise HTTPException(status_code=404)
    dest = db.split("sqlite:///")[-1]
    shutil.copy2(src, dest)
    return RedirectResponse(url="/backups", status_code=302)


@app.get("/export/pdf")
def export_pdf(session: Session = Depends(get_session)):
    # Generate a simple list PDF (Date, Customer, Pickup, Dropoff, Driver, Price, Status)
    jobs = session.exec(select(Job).order_by(Job.pickup_time.desc())).all()
    from io import BytesIO
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    x = 30; y = height - 40
    c.setFont("Helvetica-Bold", 14)
    c.drawString(x, y, "Jobs Export")
    y -= 24
    c.setFont("Helvetica-Bold", 10)
    headers = ["Date", "Customer", "Pickup", "Dropoff", "Driver", "Price", "Status"]
    colx = [30, 120, 230, 360, 490, 560, 610]
    for i,h in enumerate(headers):
        c.drawString(colx[i], y, h)
    y -= 14
    c.setFont("Helvetica", 9)
    for j in jobs:
        if y < 40:
            c.showPage()
            y = height - 40
            c.setFont("Helvetica-Bold", 10)
            for i,h in enumerate(headers):
                c.drawString(colx[i], y, h)
            y -= 14
            c.setFont("Helvetica", 9)
        date_str = str(j.pickup_time or "")
        row = [date_str[:16], (j.customer_name or "")[:12], (j.pickup_address or "")[:18], (j.dropoff_address or "")[:18], (j.driver_name or "")[:12], f"£{j.price or 0}", j.status or ""]
        for i,val in enumerate(row):
            c.drawString(colx[i], y, val)
        y -= 12
    c.showPage(); c.save()
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/pdf", headers={"Content-Disposition":"attachment; filename=jobs.pdf"})
