import base64
import logging
import collections
import json
import requests
import transaction
import zipfile
import os
import xml.etree.ElementTree as ET
import shutil

from xml.etree.ElementTree import ElementTree

from pyramid.response import Response
from pyramid.view import view_config
from phpserialize import *
from bs4 import BeautifulSoup

from pynformatics.model import EjudgeContest, EjudgeProblem, Problem, ContestsStatistic, EjudgeProblemDummy
from pynformatics.contest.ejudge.serve_internal import *
from pynformatics.contest.ejudge.configparser import ConfigParser
from pynformatics.view.utils import *
from pynformatics.utils.problemParser import getCorrectTree
from pynformatics.models import DBSession
from pynformatics.utils.check_role import check_global_role


log = logging.getLogger(__name__)

HOME_JUDGES = '/home/judges/'

# rmatics fetches every statement and its images from ejudge
RELOAD_FROM_JUDGE_TIMEOUT = 120  # seconds
PROBPICS_DIR = '/var/www/moodle_probpics'

def get_contest_xml_config_path(number):
    return "/home/judges/data/contests/{:06}.xml".format(number)

def get_contest_path(number):
    return HOME_JUDGES + '0'*(6-len(str(number))) + str(number) + '/'

def get_contest_path_conf(number):
    return get_contest_path(number) + 'conf/'

def get_problem_dir(contest_id, problem_internal_name):
    return get_contest_path(contest_id) + 'problems/' + problem_internal_name + '/'
        
def get_problem_archive_name(contest_id, problem_internal_name, revision):
    return get_contest_path(contest_id) + 'download/' + problem_internal_name + '-' + revision + '$linux.zip'

def replImg(m):
    return '<IMG' + m.group(1) + '/>' 

def makehash():
    return collections.defaultdict(makehash)

def checkCapability(request):
    if (not RequestCheckUserCapability(request, 'local/pynformatics:contest_reload')):
        raise Exception("Auth Error")

def getOrCreateContest(request, ejudge_contest_id):
    strId = getContestStrId(ejudge_contest_id);
    ejudgeCfg = EjudgeContestCfg("/home/judges/" + strId + "/conf/serve.cfg");
    contest = DBSession.query(EjudgeContest).filter(EjudgeContest.ejudge_int_id == ejudge_contest_id).first()
        
    tree = ElementTree()
    tree.parse("/home/judges/data/contests/" + strId + ".xml")
    contestName = tree.find("name").text
        
    if (contest == None):
        contest = EjudgeContest(contestName, request.matchdict['contest_id']);
        with transaction.manager:
            DBSession.add(contest);
    return [contest, ejudgeCfg]
    
def updateStatement(problem, p, contest, conf):
    use_in_statement = ""
    flag = ""
    if (conf.config.has_option("default", 0, "advanced_layout")):
        if conf.config.get("default", 0, "advanced_layout") == None:
            problem_local_config = ConfigParser(allow_no_value = True, strict = False, interpolation = None)
            problem_local_config.read(get_problem_dir(contest.ejudge_int_id, p.internal_name) + 'problem.cfg')
            
            try:
                extid = problem_local_config.get("problem", 0, "extid")[0].strip("\"")
            except:
                extid = ""
                
            if "polygon" in extid:
                revision = problem_local_config.get("problem", 0, "revision")[0].strip("\"")
                try:
                    tttt = "@" + revision
                    with zipfile.ZipFile(get_problem_archive_name(contest.ejudge_int_id, p.internal_name, revision)) as arch:
                        xml_description = arch.read("problem.xml")
                        xml_description = ET.fromstring(xml_description)
                        
                        use_in_statement = ""
                        test_num = 0
                        
                        for test_node in xml_description.findall(".//testset/tests/test"):
                            test_num += 1
                            try:
                                if test_node.attrib['sample'] == 'true':
                                    if use_in_statement != "":
                                        use_in_statement += ','
                                    use_in_statement += str(test_num)
                            except Exception as e:
                                tttt += str(e)
                                pass
                        
                        res = arch.read("statements/.html/russian/problem.html")
                        
#                        res = re.sub('<META[^>]*>', '', res.decode("utf-8"))
#                        res = re.sub('<LINK[^>]*>', '', res)
#                        res = re.sub('<BR>', '<BR/>', res)
#                        res = re.sub('&nbsp;', '&#160;', res)
#                        res = re.sub('&mdash;', '&#8212;', res)
#                        res = re.sub('&ndash;', '&#150;', res)
#                        res = re.sub('&raquo;', '&#187;', res)
#                        res = re.sub('&laquo;', '&#171;', res)
#                        res = re.sub('&middot;', '&#183;', res)
#                        res = re.sub('&ldquo;', '&#8220;', res)
#                        res = re.sub('&rdquo;', '&#8221;', res)
#                        res = re.sub('&lsquo;', '&#8216;', res)
#                        res = re.sub('&rsquo;', '&#8217;', res)
#                        res = re.sub('&times;', '&#215;', res)
#                        res = re.sub('&thinsp;', '&#8201;', res)
#                        res = re.sub('&lt;', '&#8804;', res)
#                        res = re.sub('&ne;', '&#8800;', res)
#                        res = re.sub('&le;', '&#8804;', res)
#                        res = re.sub('&ge;', '&#8805;', res)
#                        res = re.sub('<IMG([^>]*)>', replImg, res)
                        try:
                            tree = ET.fromstring(getCorrectTree(res))
                        except:
                            return "Parse Error"

                        for statement_node in tree.findall(".//div[@class='problem-statement']"):
                            for n in statement_node.findall(".//div[@class='header']"):
                                statement_node.remove(n)
                            if True or use_in_statement != "":
                                flag = "---"
                                for n in statement_node.findall(".//div[@class='sample-tests']"):
                                    statement_node.remove(n)
                            try:
                                os.mkdir("/var/www/moodle_probpics/" + str(problem.id));
                            except OSError:
                                pass
                            for img in statement_node.findall(".//img[@class='tex-graphics']"):
                                file_name = img.attrib["src"]
                                try:
                                    with open("/var/www/moodle_probpics/" + str(problem.id) + "/" + file_name, "wb") as f:
                                        f.write(arch.read("statements/.html/russian/" + file_name))
                                    img.attrib["src"] = "/moodle_probpics/" + str(problem.id)+ "/" + file_name
                                except:
                                    pass
                                    
                            for img in statement_node.findall(".//img[@class='tex-formula']"):
                                file_name = img.attrib["src"]
                                try:
                                    with open("/var/www/moodle_probpics/" + str(problem.id) + "/" + file_name, "wb") as f:
                                        f.write(arch.read("statements/.html/russian/" + file_name))
                                    img.attrib["src"] = "/moodle_probpics/" + str(problem.id)+ "/" + file_name
                                except:
                                    pass
                            parts = ET.tostring(statement_node, encoding = 'utf-8').decode("utf-8").split('$$$')
                            content = parts[0]
                            br = ['\\)', '\\(']
                            for i in range(1, len(parts)):
                                 content += br[i % 2] + parts[i]
                            problem.content = content
                        problem.sample_tests = use_in_statement
                except KeyError:
                    pass   
    problem.sample_tests = use_in_statement
    problem.generateSamples()
    return "OK" + flag + use_in_statement
    
def updateOrAddProblem(problem_id, contest, ejudgeCfg, update_statement = False):    
    problem = DBSession.query(EjudgeProblem).filter(EjudgeProblem.contest_id == contest.id).filter(EjudgeProblem.problem_id == problem_id).first()
    problemCfg = ejudgeCfg.getProblem(problem_id)
    if problem == None:
        ejudge_problem = EjudgeProblemDummy(problemCfg.long_name, contest.id, problem_id, problemCfg.short_name, contest.ejudge_int_id)
        with transaction.manager:
	        DBSession.add(ejudge_problem)
        transaction.commit()

        ejudge_problem = DBSession.query(EjudgeProblemDummy).filter(EjudgeProblemDummy.contest_id == contest.id).filter(EjudgeProblemDummy.problem_id == problem_id).first()
        problem = Problem(problemCfg.long_name, problemCfg.time_limit, problemCfg.memory_limit, problemCfg.output_only, "<p>Условие пока не опубликовано...</p>", pr_id=ejudge_problem.ejudge_prid)
        with transaction.manager:
            DBSession.add(problem)
        transaction.commit()
        problem = DBSession.query(EjudgeProblem).filter(EjudgeProblem.contest_id == contest.id).filter(EjudgeProblem.problem_id == problem_id).first()
        action = "add"
        content = ""
    else:
        session = DBSession()
        problem.ejudge_name = "" + problemCfg.long_name
        problem.name = "" + problemCfg.long_name
        if problem.name == "":
            problem.name = " " #мы не хотим иметь пустые имена
        problem.timelimit = problemCfg.time_limit 
        problem.memorylimit = problemCfg.memory_limit
        problem.output_only = problemCfg.output_only
        problem.short_id = problemCfg.short_name
        if update_statement:
            content = updateStatement(problem, problemCfg, contest, ejudgeCfg)
        session.flush()
        
        #session.commit()
        transaction.commit()
    #    DBSession.commit() 
        action = "edit"   
        
    return [problem, problemCfg, action, content]
    
        
@view_config(route_name='contest.ejudge.reload.problem', renderer='string')
def reload_problem(request):
    try:
        checkCapability(request)
        contest, ejudgeCfg = getOrCreateContest(request, request.matchdict['contest_id'])
        
        problem, problemCfg, action, content = updateOrAddProblem(request.matchdict['problem_id'], contest, ejudgeCfg, True)

        res = {"action": action, "a1": problem.ejudge_prid , "problem": problem, "contest_id" : request.matchdict['contest_id'], "problemCount" : ejudgeCfg.getProblemsCount(), "abstractProblemCount" : ejudgeCfg.getAbstractProblemsCount(), "problem" : ejudgeCfg.getProblem(request.matchdict['problem_id']).getInfo()}
        return json.dumps(res)
    except Exception as e: 
        log.exception("Request failed")
        return {"result" : "error", "message" : e.__str__()}

@view_config(route_name='contest.ejudge.reload', renderer='json')
def reload_contest(request):
    try:
        checkCapability(request)
        contest, ejudgeCfg = getOrCreateContest(request, request.matchdict['contest_id'])
        
        actions = []
        
        for pr_id in ejudgeCfg.problems:  
            try:
                problem, problemCfg, action, content = updateOrAddProblem(pr_id, contest, ejudgeCfg, True)
                actions.append([content, action, problem.name, pr_id, problem.short_id, problem.problem_id, problem.id, problem.ejudge_prid])
            except Exception as e:
               log.exception("Request failed")
               return {"pr_id": pr_id, "result" : "error", "message" : e.__str__()}
        res = {"action": actions, "name": contest.name, "contest_id" : request.matchdict['contest_id'], "problemCount" : ejudgeCfg.getProblemsCount(), "abstractProblemCount" : ejudgeCfg.getAbstractProblemsCount()}
        return res
    except Exception as e:
        log.exception("Request failed")
        return {"result" : "error", "message" : e.__str__()}

# GET as well: admins reload by opening the url, like the filesystem reload
@view_config(route_name='contest.ejudge.judge.reload', request_method=('GET', 'POST'))
@view_config(route_name='contest.ejudge.judge.reload.problem', request_method=('GET', 'POST'))
def reload_from_judge(request):
    """ Proxy View for core::contest/ejudge/<judge_id>/reload/<contest_id>[/<problem_id>]

    rmatics imports the problem, or every problem of the contest, through
    the ejudge API of the judge and routes it there with judges_settings;
    its status code and JSON body are returned, the statement images it
    returns stored in /moodle_probpics (see _store_statement_images).
    """
    if not RequestCheckUserCapability(request, 'local/pynformatics:contest_reload'):
        return Response(json_body={'result': 'error', 'message': 'Access denied'}, status=403)

    url = '{}/contest/ejudge/{}/reload/{}'.format(
        request.registry.settings['rmatics.endpoint'],
        int(request.matchdict['judge_id']), int(request.matchdict['contest_id']))
    if 'problem_id' in request.matchdict:
        url += '/{}'.format(int(request.matchdict['problem_id']))
    try:
        resp = requests.post(url, timeout=RELOAD_FROM_JUDGE_TIMEOUT)
        body = resp.json()
    except Exception:
        log.exception("Failed to reload through rmatics: %s", url)
        return Response(json_body={'result': 'error', 'message': 'rmatics is unavailable'},
                        status=502)

    data = body.get('data') if resp.status_code == 200 and isinstance(body, dict) else None
    if isinstance(data, dict):
        # a problem reload returns its result, a contest reload a result per problem
        results = [data] if 'action' in data else data.get('problems', [])
        probpics_dir = request.registry.settings.get('moodle.probpics_dir', PROBPICS_DIR)
        try:
            _store_statement_images(results, probpics_dir, data.setdefault('log', []))
        except Exception:
            log.exception("Failed to store statement images in %s", probpics_dir)
            return Response(json_body={'result': 'error',
                                       'message': 'Failed to store statement images'},
                            status=500)

    # re-encoded, so only JSON ever reaches the browser
    return Response(json_body=body, status=resp.status_code)

def _store_statement_images(results, probpics_dir, log_lines):
    """ Write the statement images of the reload results to
    <probpics_dir>/<problem_id>/, where the statements link them, and
    replace them in the results with the names of the written files.
    The steps are added to the reload log.
    """
    for result in results:
        for problem in result.get('problems', []):
            images = problem.pop('images', None)
            if not images:
                continue
            problem_dir = os.path.join(probpics_dir, str(int(problem['id'])))
            os.makedirs(problem_dir, exist_ok=True)
            written = []
            for name, data in images.items():
                name = os.path.basename(name)
                if not name or name.startswith('.'):
                    log.warning("Skipped statement image %r of problem %s", name, problem['id'])
                    log_lines.append('pynformatics warning: skipped statement image {!r} of problem {}'
                                     .format(name, problem['id']))
                    continue
                with open(os.path.join(problem_dir, name), 'wb') as f:
                    f.write(base64.b64decode(data))
                written.append(name)
            problem['images'] = sorted(written)
            log.info("Stored %d statement image(s) of problem %s in %s",
                     len(written), problem['id'], problem_dir)
            log_lines.append('pynformatics info: stored {} statement image(s) of problem {} in {}: {}'
                             .format(len(written), problem['id'], problem_dir,
                                     ', '.join(sorted(written))))

@view_config(route_name='contest.ejudge.get_table', renderer='pynformatics:templates/language_table.mak')
def get_table(request):
    try:
        checkCapability(request)
        
        columns = dict()
        header = '<tr><td>contest</td>'
        contests = dict()
        i = 1

        langs = []
        options = []
        
        for contest_id in sorted(all_contests()):
            if contest_id in [1651, 1887, 1850, 1851]:
                continue
            cfg_file = HOME_JUDGES + contest_id + '/conf/serve.cfg'
            try:
                contest = EjudgeContestCfg(cfg_file)
            except IOError:
                pass
            except UnicodeDecodeError:
                print(cfg_file)
            except KeyError:
                print(cfg_file)
            section = 'language'
                
            try:
                for i in range(contest.config.get_sections_count(section)):
                    cur_options = contest.config.options(section, i)
                    cur_id =  contest.config.get(section, i, 'id')[0]
                    if cur_id not in langs:
                        langs += [cur_id]
                    for opt in cur_options:
                        if opt not in options:
                            options += [opt]
            except:
                return {"status": False, "message" : str(contest_id)}
            
        res = collections.defaultdict(lambda : collections.defaultdict(dict))

        strr = ""
        
        for contest_id in sorted(all_contests()):
            if contest_id in [1651, 1881, 1850, 1851]:
                continue
            cfg_file = HOME_JUDGES + contest_id + '/conf/serve.cfg'
            try:
                contest = EjudgeContestCfg(cfg_file)
            except IOError:
                pass
            except UnicodeDecodeError:
                print(cfg_file)
            except KeyError:
                print(cfg_file)
            section = 'language'
            
            for l in langs:
                for opt in options:
                    res[l][opt][contest_id] = ''
            
            for i in range(contest.config.get_sections_count(section)):
                cur_id =  contest.config.get(section, i, 'id')[0]
                for opt in options:
                    r = contest.config.get(section, i, opt, raw = True, fallback = '-')
                    if r != None:
                        res[cur_id][opt][contest_id] = ",".join(r)
                    if res[cur_id][opt][contest_id] == '':
                        res[cur_id][opt][contest_id] = "+"
                    if res[cur_id][opt][contest_id] == '-':
                        res[cur_id][opt][contest_id] = ""            
        return { "tmp":strr, "result" : res, "status": True, "langs" : langs, "options" : options, "contests" : sorted(all_contests())}
    except Exception as e: 
        log.exception("Request failed")
        return {"status": False, "result" : "error", "message" : e.__str__()}

@view_config(route_name="contest.ejudge.statistic", renderer="pynformatics:templates/contest_statistic.mak")
def contest_statistic(request):
    statistic = DBSession.query(ContestsStatistic, EjudgeContest)\
    .join(EjudgeContest, EjudgeContest.ejudge_int_id == ContestsStatistic.contest_id)\
    .order_by(ContestsStatistic.submits_count.desc()).all()
    contests = {int(c_id) for c_id in all_contests()}

    result = list()

    for statistic_elem, ej_contest in statistic:
        if statistic_elem.contest_id in contests:
            result.append({"contest_id": statistic_elem.contest_id, 
                           "name": ej_contest.name, 
                           "submits_count": statistic_elem.submits_count,
                           "cloned": ej_contest.cloned})

    return {"contests": result}

@view_config(route_name="contest.ejudge.clone", renderer="pynformatics:templates/cloned.mak")
@check_global_role(("admin"))
def clone_contest(request):
    """
    Копирует контест с contest_id из url, дает ему первый свободный id
    Все moodle задачи ассоциированные с копируемым контестом, перенаправляет на контест копию
    !!!Текущая версия невалидно работает с контестами, которые уже являются копиями

    Требуется наличие папки empty_contest в /home/judges в которой хранится шаблон для пустого контеста
    """
    try:
        contest_id = int(request.matchdict["contest_id"])
    except ValueError:
        return {"status": "error", "message": "contest_id must be int"}

    contests = {int(c_id) for c_id in all_contests()}

    if contest_id not in contests:
        return {"status": "error", "message": "this contest does not exist"}        

    # скопируем xml
    new_contest_id = max(contests) + 1
    shutil.copyfile(get_contest_xml_config_path(contest_id), get_contest_xml_config_path(new_contest_id))
    os.chmod(get_contest_xml_config_path(new_contest_id), 0o777)
    # изменим в нем имя и id
    with open(get_contest_xml_config_path(new_contest_id), encoding='utf8') as new_xml_file:
        soup = BeautifulSoup(new_xml_file.read())
    contest_tag = soup.find("contest")
    contest_tag["id"] = str(new_contest_id)
    name_tag = soup.find("name")
    name_tag.string = name_tag.string + " (Копия 1)"
    with open(get_contest_xml_config_path(new_contest_id), "w", encoding='utf8') as xml_file:
        print(soup, file=xml_file, end="")

    # создаем каталог контеста и копируем все кроме var
    shutil.copytree(get_contest_path(contest_id), get_contest_path(new_contest_id), ignore=lambda src, names: ["var"])
    # копируем пустой var
    shutil.copytree("/home/judges/empty_contest/var", get_contest_path(new_contest_id) + "/var")

    # изменяем contest_id в serve.cfg
    with open(get_contest_path_conf(new_contest_id) + "serve.cfg", "r", encoding='utf8') as cfg_file:
        serv_cfg_lines = cfg_file.readlines()
    for i, line in enumerate(serv_cfg_lines):
        if line.startswith("contest_id"):
            serv_cfg_lines[i] = "contest_id = {}\n".format(new_contest_id)

    with open(get_contest_path_conf(new_contest_id) + "serve.cfg", "w", encoding='utf8') as cfg_file:
        cfg_file.write("".join(serv_cfg_lines))

    # вносим изменения в базу
    DBSession.query(EjudgeProblem)\
                    .filter(EjudgeProblem.ejudge_contest_id==contest_id)\
                    .update({"ejudge_contest_id": new_contest_id, "secondary_ejudge_contest_id": contest_id}) # переподвешиваем задачи
    DBSession.query(EjudgeContest)\
                    .filter(EjudgeContest.ejudge_int_id == contest_id)\
                    .update({"cloned": 1}) # проставляем флаг cloned
    
    return {"result": "OK", "new_contest_id": new_contest_id, "contest_id": contest_id}
