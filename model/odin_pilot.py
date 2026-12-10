from datetime import date
from __init__ import db


class OdinPilot(db.Model):
    __tablename__ = 'odin_pilot'
    id = db.Column(db.Integer, primary_key=True)
    organization = db.Column(db.String(120), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(255), nullable=False)
    message = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(12), nullable=False, default='new')
    submitted = db.Column(db.Date, nullable=False, default=date.today)
    follow_up = db.Column(db.Date)
    ocs_person_id = db.Column(db.Integer, nullable=True)

    def read(self):
        return dict(ocs_person_id=self.ocs_person_id, id=self.id, organization=self.organization, name=self.name, email=self.email,
                    message=self.message, status=self.status, submitted=self.submitted.isoformat(),
                    follow_up=self.follow_up.isoformat() if self.follow_up else None)


def build_follow_up_queue(requests, today):
    """Oldest outstanding action first, using submission day until first contact."""
    queue = []
    for inquiry in requests:
        if inquiry.status == 'new':
            due = inquiry.submitted
        elif inquiry.status == 'contacted' and inquiry.follow_up and inquiry.follow_up <= today:
            due = inquiry.follow_up
        else:
            continue
        queue.append((due, inquiry.id))
    return [request_id for _, request_id in sorted(queue)]
