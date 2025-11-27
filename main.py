from fastapi import FastAPI
import time
import os
from dotenv import load_dotenv

load_dotenv()

app = FastAPI()

@app.get("/")
def read_root():
    return {"Status": "Active"}

@app.get("/long-process")
def long_process():
    # Simulating that long task you were worried about
    time.sleep(10) 
    return {"message": "Process finished after 10 seconds"}
