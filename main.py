from fastapi import FastAPI
import time

app = FastAPI()

@app.get("/")
def read_root():
    return {"Status": "Active"}

@app.get("/long-process")
def long_process():
    # Simulating that long task you were worried about
    time.sleep(10) 
    return {"message": "Process finished after 10 seconds"}
