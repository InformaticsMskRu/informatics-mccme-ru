import unittest
from types import SimpleNamespace
from unittest import mock

from pynformatics.view import comment as comment_view
from pynformatics.view import utils as view_utils

STUDENT = 10
OTHER = 11
TEACHER = 12


class AddCommentTests(unittest.TestCase):
    def _call(self, params, run=SimpleNamespace(user_id=STUDENT, context_source=None), form=None,
              headers={'X-Requested-With': 'XMLHttpRequest'}):
        if form is None:
            # Exactly what mod/statements/js/module.js posts.
            form = {'run_id': '7', 'comment': '<b>hi</b>', 'lines': ''}
        request = SimpleNamespace(params=form, matchdict={}, headers=headers)
        with mock.patch.object(comment_view, 'GetUserCourseContextParams', return_value=params), \
                mock.patch.object(comment_view, 'DBSession') as session, \
                mock.patch.object(comment_view, 'transaction'), \
                mock.patch.object(comment_view, 'Comment') as model:
            session.execute.return_value.first.return_value = run
            result = comment_view.add(request)
        return result, session, model

    def test_admin_comments_on_a_student_run(self):
        result, session, model = self._call({'user_id': TEACHER, 'is_admin': True})

        self.assertEqual(result, {'result': 'ok'})
        self.assertEqual(session.execute.call_args[0][1], {'run_id': 7})
        fields = model.call_args[1]
        self.assertEqual(fields['py_run_id'], 7)
        self.assertEqual(fields['user_id'], STUDENT)
        self.assertEqual(fields['author_user_id'], TEACHER)
        self.assertEqual(fields['comment'], '&lt;b&gt;hi&lt;/b&gt;')
        session.add.assert_called_once_with(model.return_value)

    def test_author_of_the_run_may_comment(self):
        result, session, _ = self._call({'user_id': STUDENT, 'is_admin': False})

        self.assertEqual(result, {'result': 'ok'})
        session.add.assert_called_once()

    def test_teacher_of_the_course_may_comment(self):
        result, session, _ = self._call(
            {'user_id': TEACHER, 'is_admin': False, 'context_source': 5},
            run=SimpleNamespace(user_id=STUDENT, context_source=5))

        self.assertEqual(result, {'result': 'ok'})
        session.add.assert_called_once()

    def test_stranger_is_refused(self):
        result, session, _ = self._call({'user_id': OTHER, 'is_admin': False})

        self.assertEqual(result['message'], 'Not found')
        session.add.assert_not_called()

    def test_unknown_run(self):
        result, session, _ = self._call({'user_id': TEACHER, 'is_admin': True}, run=None)

        self.assertEqual(result['message'], 'Not found')
        session.add.assert_not_called()

    def test_anonymous(self):
        result, session, _ = self._call(None)

        self.assertEqual(result['message'], 'Not authorized')
        session.add.assert_not_called()

    def test_run_id_is_required(self):
        result, session, _ = self._call({'user_id': TEACHER, 'is_admin': True}, form={'comment': 'x'})

        self.assertEqual(result['message'], 'Run id required')
        session.add.assert_not_called()

    def test_plain_form_post_is_refused(self):
        result, session, _ = self._call({'user_id': TEACHER, 'is_admin': True}, headers={})

        self.assertEqual(result['message'], 'XMLHttpRequest required')
        session.add.assert_not_called()

    def test_failure_does_not_leak_details(self):
        class BrokenRun:
            @property
            def user_id(self):
                raise RuntimeError('boom')

        with self.assertLogs(comment_view.log, 'ERROR'):
            result, session, _ = self._call({'user_id': TEACHER, 'is_admin': False}, run=BrokenRun())

        self.assertEqual(result, {'result': 'error', 'message': 'Internal server error'})
        session.add.assert_not_called()

    def test_rights_that_are_checked(self):
        request = SimpleNamespace(params={'run_id': '7'}, matchdict={},
                                  headers={'X-Requested-With': 'XMLHttpRequest'})
        with mock.patch.object(comment_view, 'GetUserCourseContextParams', return_value=None) as check:
            comment_view.add(request)

        check.assert_called_once_with(request, 'mod/statement:view_source', 'moodle/ejudge_submits:comment',
                                      local_role=True)

    def test_teacher_of_another_course_is_refused(self):
        result, session, _ = self._call(
            {'user_id': TEACHER, 'is_admin': False, 'context_source': 6},
            run=SimpleNamespace(user_id=STUDENT, context_source=5))

        self.assertEqual(result['message'], 'Not found')
        session.add.assert_not_called()


class CommentJsonTests(unittest.TestCase):
    def _json(self, row):
        from pynformatics.model import comment as comment_model
        item = comment_model.Comment(id=1, py_run_id=7, comment='hi')
        with mock.patch.object(comment_model, 'DBSession') as session:
            session.execute.return_value.first.return_value = row
            result = item.__json__(None)
        self.assertEqual(session.execute.call_args[0][1], {'run_id': 7})
        return result

    def test_problem_comes_from_the_pynformatics_run(self):
        result = self._json(SimpleNamespace(id=104, name='Text'))

        self.assertEqual((result['problem_id'], result['problem_name']), (104, 'Text'))
        self.assertEqual(result['run_id'], 7)
        self.assertNotIn('contest_id', result)

    def test_run_without_a_problem(self):
        result = self._json(None)

        self.assertEqual((result['problem_id'], result['problem_name']), (None, None))

    def test_stored_in_pynformatics(self):
        from pynformatics.model.comment import Comment

        self.assertEqual(Comment.__table__.fullname, 'pynformatics.run_comments')


class CourseRoleCheckTests(unittest.TestCase):
    def _sent_params(self, **kwargs):
        request = SimpleNamespace(
            cookies={'MoodleSession': 'sid'}, params={'course_id': '5'},
            registry=SimpleNamespace(settings={'moodle.token': 't', 'moodle.host': 'h', 'moodle.url': 'u'}))
        answer = {'user_id': TEACHER, 'capability': {'status': True}}
        with mock.patch.object(view_utils.requests, 'post') as post:
            post.return_value.json.return_value = answer
            view_utils.GetUserCourseContextParams(request, 'course_cap', 'admin_cap', **kwargs)
        return [c[1]['params'] for c in post.call_args_list if c[1]['params']['capability']]

    def test_local_role_is_asked_for_the_course_check_only(self):
        admin, course = self._sent_params(local_role=True)

        self.assertNotIn('localrole', admin)
        self.assertEqual((course['courseid'], course['localrole']), (5, 1))

    def test_other_callers_are_unchanged(self):
        for params in self._sent_params():
            self.assertNotIn('localrole', params)
