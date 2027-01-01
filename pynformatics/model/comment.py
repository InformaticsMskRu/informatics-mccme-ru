"""Comments on runs"""

from sqlalchemy import Column, ForeignKey, text
from sqlalchemy.types import Integer, DateTime, Text, Unicode, Boolean
from sqlalchemy.orm import relationship, backref
from pynformatics.model.meta import Base
from pynformatics.models import DBSession
from pynformatics.model import User, SimpleUser
# Not used here: importing it registers the 'Run' mapper that other models refer to by name.
from pynformatics.model.run import Run  # noqa: F401


class Comment(Base):
    __tablename__ = "run_comments"
    __table_args__ = {'schema': 'pynformatics'}

    id = Column(Integer, primary_key=True)
    date = Column(DateTime)
    run_id = Column(Integer)  # ejudge run id, old comments only
    contest_id = Column(Integer)  # ejudge contest id, old comments only
    user_id = Column(Integer)
    author_user_id = Column(Integer, ForeignKey('moodle.mdl_user.id'))
    author_user = relationship(SimpleUser, backref = backref('simpleuser1'), uselist=False, lazy=False, primaryjoin = author_user_id == SimpleUser.id)
    lines = Column(Text)
    comment = Column(Unicode)
    is_read = Column(Boolean)
    py_run_id = Column(Integer)

    def _problem(self):
        """(id, name) of the commented run's problem, or None if it cannot be found."""
        return DBSession.execute(
            text('SELECT p.id, p.name FROM pynformatics.runs r '
                 'JOIN moodle.mdl_problems p ON p.id = r.problem_id WHERE r.id = :run_id'),
            {'run_id': self.py_run_id},
        ).first()

    def __json__(self, request):
        problem = self._problem()
        return {
            'date' : str(self.date),
            'id' :  self.id,
            'run_id' : self.run_id,
            'user_id' : self.user_id,
            'contest_id' : self.contest_id,
            'author_user_id' : self.author_user_id,
            'lines' : self.lines,
            'comment' : self.comment,
            'is_read' : self.is_read,
            'problem_id' : problem.id if problem else None,
            'problem_name' : problem.name if problem else None
        }
