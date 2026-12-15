from pydantic import BaseModel


class ActivityOut(BaseModel):
    uploads: int  # upload jobs running in this process
    rendering: bool  # an FL Studio render is running
