from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from src.http.data_controller import influx_data_router

app = FastAPI()
app.mount('/static', StaticFiles(directory='src/static'), name='static')
app.include_router(influx_data_router)

# Opening/restarting the GUI must not invoke Stop against an active simulation.
